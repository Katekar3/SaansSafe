"""Unit tests for AQI categorization, forecast summarization, caching, and Open-Meteo retries."""

from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest

from app.cache import TTLCache
from app.clients.open_meteo import ExternalServiceError, OpenMeteoClient
from app.config import Settings
from app.models.schemas import (
    AQICategory,
    AirQualityResponse,
    GeocodeResponse,
    HourlyForecastPoint,
)
from app.services.aqi_service import AQIService, classify_us_aqi, summarize_forecast


@pytest.mark.parametrize(
    ("aqi", "expected_category", "expected_code"),
    [
        (0, AQICategory.GOOD, "good"),
        (50, AQICategory.GOOD, "good"),
        (51, AQICategory.MODERATE, "moderate"),
        (100, AQICategory.MODERATE, "moderate"),
        (101, AQICategory.UNHEALTHY_SENSITIVE, "usg"),
        (150, AQICategory.UNHEALTHY_SENSITIVE, "usg"),
        (151, AQICategory.UNHEALTHY, "unhealthy"),
        (200, AQICategory.UNHEALTHY, "unhealthy"),
        (201, AQICategory.VERY_UNHEALTHY, "very_unhealthy"),
        (300, AQICategory.VERY_UNHEALTHY, "very_unhealthy"),
        (301, AQICategory.HAZARDOUS, "hazardous"),
        (500, AQICategory.HAZARDOUS, "hazardous"),
        (720, AQICategory.HAZARDOUS, "hazardous"),
        (-10, AQICategory.GOOD, "good"),
    ],
)
def test_classify_us_aqi_bands(
    aqi: int, expected_category: AQICategory, expected_code: str
) -> None:
    """All EPA US AQI breakpoint boundaries and clamping should map accurately."""
    category, code, message = classify_us_aqi(aqi)
    assert category == expected_category
    assert code == expected_code
    assert len(message) > 10


def test_summarize_forecast_identifies_best_window_and_worsening_trend() -> None:
    """summarize_forecast should detect peak, lowest, best 3h window, and trend."""
    points = [
        HourlyForecastPoint(time=f"2026-11-27T{h:02d}:00", us_aqi=aqi)
        for h, aqi in enumerate(
            [90, 80, 70, 75, 85, 95, 110, 120, 130, 150, 170, 180, 190, 200]
        )
    ]
    summary = summarize_forecast(points)
    assert summary.peak_aqi == 200
    assert summary.peak_time == "2026-11-27T13:00"
    assert summary.lowest_aqi == 70
    assert summary.best_window == "01:00–03:00"
    assert summary.trend == "worsening"


@pytest.mark.asyncio
async def test_aqi_service_uses_ttl_cache(
    sample_geocode_payload: dict[str, Any],
    sample_open_meteo_aqi_payload: dict[str, Any],
) -> None:
    """AQIService should cache geocode and AQI lookups across repeat calls."""
    mock_client = AsyncMock(spec=OpenMeteoClient)
    mock_client.geocode.return_value = sample_geocode_payload["results"]
    mock_client.fetch_air_quality.return_value = sample_open_meteo_aqi_payload

    service = AQIService(
        client=mock_client,
        geocode_cache=TTLCache[GeocodeResponse](ttl_seconds=600),
        aqi_cache=TTLCache[AirQualityResponse](ttl_seconds=600),
    )

    geo_first = await service.search_locations("Lahore", limit=5)
    geo_second = await service.search_locations("  lahore ", limit=5)
    assert geo_first.cached is False
    assert geo_second.cached is True
    assert len(geo_second.results) == 1
    assert mock_client.geocode.await_count == 1

    aqi_first = await service.get_air_quality(31.558, 74.3507)
    aqi_second = await service.get_air_quality(31.5581, 74.3506)
    assert aqi_first.cached is False
    assert aqi_second.cached is True
    assert aqi_first.category == AQICategory.UNHEALTHY
    assert len(aqi_first.forecast_24h) == 24
    assert mock_client.fetch_air_quality.await_count == 1


@pytest.mark.asyncio
async def test_open_meteo_client_retries_transient_503_then_succeeds(
    test_settings: Settings,
) -> None:
    """OpenMeteoClient should retry transient 5xx responses and succeed on recovery."""
    attempts = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            return httpx.Response(503, json={"error": "busy"})
        return httpx.Response(200, json={"results": [{"name": "Delhi", "latitude": 28.6, "longitude": 77.2}]})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenMeteoClient(http_client=http_client, settings=test_settings)
        results = await client.geocode("Delhi", count=3)

    assert attempts == 2
    assert len(results) == 1
    assert results[0]["name"] == "Delhi"


@pytest.mark.asyncio
async def test_open_meteo_client_raises_external_error_after_retries(
    test_settings: Settings,
) -> None:
    """Persistent upstream 500 errors must raise ExternalServiceError."""
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(500, json={"error": "down"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http_client:
        client = OpenMeteoClient(http_client=http_client, settings=test_settings)
        with pytest.raises(ExternalServiceError):
            await client.fetch_air_quality(31.5, 74.3)
