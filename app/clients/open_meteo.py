"""Async Open-Meteo API client with connection pooling, timeouts, and retries."""

import asyncio
import logging
from typing import Any

import httpx

from app.config import FORECAST_HOURS, Settings

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS_CODES = frozenset({429, 500, 502, 503, 504})


class ExternalServiceError(Exception):
    """Raised when an upstream external API fails after retries."""


class OpenMeteoClient:
    """Async client for Open-Meteo Air Quality and Geocoding APIs."""

    def __init__(self, http_client: httpx.AsyncClient, settings: Settings) -> None:
        """Initialize client with a shared httpx.AsyncClient and app settings."""
        self._http_client = http_client
        self._settings = settings

    async def geocode(self, query: str, count: int) -> list[dict[str, Any]]:
        """Look up geographic coordinates for a city or place name."""
        params: dict[str, Any] = {
            "name": query,
            "count": count,
            "language": "en",
            "format": "json",
        }
        payload = await self._get_json(self._settings.open_meteo_geocode_url, params)
        results = payload.get("results")
        return results if isinstance(results, list) else []

    async def fetch_air_quality(
        self, latitude: float, longitude: float
    ) -> dict[str, Any]:
        """Fetch current US AQI, pollutants, and 24-hour forecast for coordinates."""
        params: dict[str, Any] = {
            "latitude": latitude,
            "longitude": longitude,
            "current": "us_aqi,pm2_5,pm10,nitrogen_dioxide,ozone",
            "hourly": "us_aqi,pm2_5,pm10,nitrogen_dioxide,ozone",
            "forecast_hours": FORECAST_HOURS,
            "timezone": "auto",
        }
        return await self._get_json(self._settings.open_meteo_aqi_url, params)

    async def _get_json(self, url: str, params: dict[str, Any]) -> dict[str, Any]:
        """Perform an HTTP GET with bounded retries and exponential backoff."""
        max_attempts = self._settings.http_max_retries + 1
        last_error: Exception | None = None

        for attempt in range(max_attempts):
            try:
                response = await self._http_client.get(url, params=params)
                if response.status_code in _RETRYABLE_STATUS_CODES:
                    raise httpx.HTTPStatusError(
                        f"Retryable status {response.status_code}",
                        request=response.request,
                        response=response,
                    )
                response.raise_for_status()
                data = response.json()
                if not isinstance(data, dict):
                    raise ExternalServiceError("Upstream API returned unexpected format")
                return data
            except (httpx.TimeoutException, httpx.TransportError, httpx.HTTPStatusError) as exc:
                last_error = exc
                status_code = (
                    exc.response.status_code
                    if isinstance(exc, httpx.HTTPStatusError)
                    else None
                )
                is_retryable = status_code is None or status_code in _RETRYABLE_STATUS_CODES
                if not is_retryable or attempt >= max_attempts - 1:
                    break
                delay = self._settings.http_retry_backoff_seconds * (2**attempt)
                logger.warning(
                    "Transient Open-Meteo request failure; retrying",
                    extra={
                        "attempt": attempt + 1,
                        "max_attempts": max_attempts,
                        "status_code": status_code,
                        "delay_seconds": delay,
                    },
                )
                await asyncio.sleep(delay)
            except ValueError as exc:
                logger.error("Invalid JSON from Open-Meteo: %s", exc)
                raise ExternalServiceError("Upstream API returned invalid data") from exc

        logger.error("Open-Meteo request failed after %d attempts: %s", max_attempts, last_error)
        raise ExternalServiceError("Unable to retrieve air quality data right now")
