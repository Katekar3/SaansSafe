"""Route-level integration tests using httpx.AsyncClient and mocked external services."""

from collections.abc import AsyncIterator
from typing import Any
from unittest.mock import AsyncMock

import httpx
import pytest
import pytest_asyncio

from app.clients.gemini import GeminiAdviceClient
from app.clients.open_meteo import ExternalServiceError
from app.config import MEDICAL_DISCLAIMER, Settings
from app.main import create_app
from app.models.schemas import AdvicePayload


@pytest_asyncio.fixture
async def client_with_mocks(
    test_settings: Settings,
    sample_geocode_payload: dict[str, Any],
    sample_open_meteo_aqi_payload: dict[str, Any],
    sample_gemini_payload: AdvicePayload,
) -> AsyncIterator[tuple[httpx.AsyncClient, Any]]:
    """Create an isolated FastAPI app with lifespan started and external clients mocked."""
    app = create_app(custom_settings=test_settings)
    async with app.router.lifespan_context(app):
        open_meteo_mock = AsyncMock()
        open_meteo_mock.geocode.return_value = sample_geocode_payload["results"]
        open_meteo_mock.fetch_air_quality.return_value = sample_open_meteo_aqi_payload
        app.state.aqi_service._client = open_meteo_mock

        llm_mock = AsyncMock(spec=GeminiAdviceClient)
        llm_mock.name = "gemini"
        llm_mock.is_configured = True
        llm_mock.generate_structured_advice.return_value = sample_gemini_payload
        app.state.advice_service._primary_client = llm_mock

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            yield client, app


@pytest.mark.asyncio
async def test_index_and_health_and_security_headers(
    client_with_mocks: tuple[httpx.AsyncClient, Any],
) -> None:
    """GET / and GET /health should succeed with defensive security headers."""
    client, _ = client_with_mocks

    home_resp = await client.get("/")
    assert home_resp.status_code == 200
    assert "Urban Air Quality Assistant" in home_resp.text
    assert "content-security-policy" in home_resp.headers
    assert home_resp.headers.get("x-content-type-options") == "nosniff"
    assert home_resp.headers.get("x-frame-options") == "DENY"
    assert home_resp.headers.get("referrer-policy") == "strict-origin-when-cross-origin"
    assert "max-age" in home_resp.headers.get("strict-transport-security", "")
    assert home_resp.headers.get("cross-origin-opener-policy") == "same-origin"
    assert home_resp.headers.get("cross-origin-resource-policy") == "same-origin"

    health_resp = await client.get("/health")
    assert health_resp.status_code == 200
    assert health_resp.json()["status"] == "ok"


@pytest.mark.asyncio
async def test_geocode_and_air_quality_routes(
    client_with_mocks: tuple[httpx.AsyncClient, Any],
) -> None:
    """Valid geocode and air-quality requests return structured responses."""
    client, _ = client_with_mocks

    geo_resp = await client.get("/api/v1/geocode", params={"q": "Lahore", "limit": 3})
    assert geo_resp.status_code == 200
    geo_data = geo_resp.json()
    assert geo_data["results"][0]["name"] == "Lahore"

    aqi_resp = await client.get("/api/v1/air-quality", params={"lat": 31.55, "lon": 74.35})
    assert aqi_resp.status_code == 200
    aqi_data = aqi_resp.json()
    assert aqi_data["us_aqi"] == 182
    assert aqi_data["category"] == "Unhealthy"
    assert len(aqi_data["forecast_24h"]) == 24
    assert aqi_data["disclaimer"] == MEDICAL_DISCLAIMER


@pytest.mark.asyncio
async def test_invalid_inputs_return_422_without_stack_traces(
    client_with_mocks: tuple[httpx.AsyncClient, Any],
) -> None:
    """Invalid query params or body payloads must return clean 422 responses."""
    client, _ = client_with_mocks

    bad_geo = await client.get("/api/v1/geocode", params={"q": "a"})
    assert bad_geo.status_code == 422

    bad_sanitized_geo = await client.get("/api/v1/geocode", params={"q": "<<<>>>"})
    assert bad_sanitized_geo.status_code == 422

    bad_aqi = await client.get("/api/v1/air-quality", params={"lat": 95.0, "lon": 74.35})
    assert bad_aqi.status_code == 422

    bad_advice = await client.post(
        "/api/v1/advice",
        json={
            "latitude": 31.55,
            "longitude": 74.35,
            "location_name": "Lahore",
            "profile": {"commute_mode": "invalid_mode"},
        },
    )
    assert bad_advice.status_code == 422
    assert "Traceback" not in bad_advice.text


@pytest.mark.asyncio
async def test_advice_route_success_and_fallback_on_error(
    client_with_mocks: tuple[httpx.AsyncClient, Any],
) -> None:
    """POST /api/v1/advice returns Gemini output and falls back cleanly on upstream error."""
    client, app = client_with_mocks
    payload = {
        "latitude": 31.55,
        "longitude": 74.35,
        "location_name": "Lahore",
        "profile": {
            "has_children": True,
            "has_elderly": False,
            "has_sensitive_members": True,
            "commute_mode": "car",
            "cooking_fuel": "natural_gas_lpg",
            "work_from_home": False,
            "has_air_purifier": True,
        },
    }

    resp = await client.post("/api/v1/advice", json=payload)
    assert resp.status_code == 200
    body = resp.json()
    assert body["source"] == "gemini"
    assert body["disclaimer"] == MEDICAL_DISCLAIMER

    # Force external error on AQI route -> generic 502 error message
    app.state.aqi_service._client.fetch_air_quality.side_effect = ExternalServiceError("boom")
    err_resp = await client.get("/api/v1/air-quality", params={"lat": 10.0, "lon": 20.0})
    assert err_resp.status_code == 502
    assert "boom" not in err_resp.text


@pytest.mark.asyncio
async def test_rate_limiting_enforced_per_ip(
    sample_geocode_payload: dict[str, Any],
) -> None:
    """Exceeding rate_limit_requests within the window must return HTTP 429."""
    strict_settings = Settings(
        environment="test",
        rate_limit_requests=3,
        rate_limit_window_seconds=60,
    )
    app = create_app(custom_settings=strict_settings)
    async with app.router.lifespan_context(app):
        open_meteo_mock = AsyncMock()
        open_meteo_mock.geocode.return_value = sample_geocode_payload["results"]
        app.state.aqi_service._client = open_meteo_mock

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
            for _ in range(3):
                ok_resp = await client.get("/api/v1/geocode", params={"q": "Lahore"})
                assert ok_resp.status_code == 200

            limited_resp = await client.get("/api/v1/geocode", params={"q": "Lahore"})
            assert limited_resp.status_code == 429
            assert "Retry-After" in limited_resp.headers
