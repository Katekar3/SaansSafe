"""Air quality and geocoding business logic, categorization, and caching."""

from typing import Any

from app.cache import TTLCache
from app.clients.open_meteo import OpenMeteoClient
from app.config import (
    AQI_CATEGORY_BANDS,
    COORDINATE_CACHE_PRECISION,
    FORECAST_HOURS,
    MAX_US_AQI,
    MEDICAL_DISCLAIMER,
)
from app.models.schemas import (
    AQICategory,
    AirQualityResponse,
    ForecastSummary,
    GeocodeResponse,
    GeocodeResult,
    HourlyForecastPoint,
    Pollutants,
)

_BEST_WINDOW_SPAN_HOURS = 3
_TREND_SAMPLE_HOURS = 6
_TREND_DELTA_THRESHOLD = 10.0


def classify_us_aqi(us_aqi: int | float | None) -> tuple[AQICategory, str, str]:
    """Map a US AQI value to its official EPA category, CSS code, and guidance."""
    if us_aqi is None:
        return (
            AQICategory.MODERATE,
            "moderate",
            "Live AQI reading is temporarily unavailable; monitor local conditions.",
        )

    bounded = max(0, min(MAX_US_AQI, int(round(us_aqi))))
    for upper_bound, label, code, message in AQI_CATEGORY_BANDS:
        if bounded <= upper_bound:
            return AQICategory(label), code, message

    _, label, code, message = AQI_CATEGORY_BANDS[-1]
    return AQICategory(label), code, message


def _safe_float(value: Any) -> float | None:
    """Convert numeric upstream values to rounded non-negative floats."""
    if value is None:
        return None
    try:
        numeric = float(value)
    except (TypeError, ValueError):
        return None
    if numeric < 0:
        return 0.0
    return round(numeric, 1)


def _safe_aqi(value: Any) -> int | None:
    """Convert numeric AQI values to bounded integer US AQI."""
    if value is None:
        return None
    try:
        numeric = int(round(float(value)))
    except (TypeError, ValueError):
        return None
    return max(0, min(MAX_US_AQI, numeric))


def _format_hour_label(iso_timestamp: str) -> str:
    """Extract HH:MM from an ISO timestamp string for concise window labels."""
    if "T" in iso_timestamp:
        time_part = iso_timestamp.split("T", 1)[1]
        return time_part[:5]
    return iso_timestamp[:5]


def summarize_forecast(points: list[HourlyForecastPoint]) -> ForecastSummary:
    """Compute peak AQI, lowest AQI, best 3-hour window, and 24h trend."""
    valid_points = [point for point in points if point.us_aqi is not None]
    if not valid_points:
        return ForecastSummary()

    peak_point = max(valid_points, key=lambda p: p.us_aqi or 0)
    lowest_point = min(valid_points, key=lambda p: p.us_aqi or 0)

    best_window: str | None = None
    if len(valid_points) >= _BEST_WINDOW_SPAN_HOURS:
        best_avg = float("inf")
        best_start_idx = 0
        for idx in range(len(valid_points) - _BEST_WINDOW_SPAN_HOURS + 1):
            window = valid_points[idx : idx + _BEST_WINDOW_SPAN_HOURS]
            avg = sum(p.us_aqi or 0 for p in window) / _BEST_WINDOW_SPAN_HOURS
            if avg < best_avg:
                best_avg = avg
                best_start_idx = idx
        start_label = _format_hour_label(valid_points[best_start_idx].time)
        end_label = _format_hour_label(
            valid_points[best_start_idx + _BEST_WINDOW_SPAN_HOURS - 1].time
        )
        best_window = f"{start_label}–{end_label}"
    else:
        hour_label = _format_hour_label(lowest_point.time)
        best_window = hour_label

    trend = "steady"
    if len(valid_points) >= _TREND_SAMPLE_HOURS * 2:
        early_avg = (
            sum(p.us_aqi or 0 for p in valid_points[:_TREND_SAMPLE_HOURS])
            / _TREND_SAMPLE_HOURS
        )
        late_avg = (
            sum(p.us_aqi or 0 for p in valid_points[-_TREND_SAMPLE_HOURS:])
            / _TREND_SAMPLE_HOURS
        )
        delta = late_avg - early_avg
        if delta <= -_TREND_DELTA_THRESHOLD:
            trend = "improving"
        elif delta >= _TREND_DELTA_THRESHOLD:
            trend = "worsening"

    return ForecastSummary(
        peak_aqi=peak_point.us_aqi,
        peak_time=peak_point.time,
        lowest_aqi=lowest_point.us_aqi,
        best_window=best_window,
        trend=trend,  # type: ignore[arg-type]
    )


class AQIService:
    """Coordinates geocoding, live AQI retrieval, forecast parsing, and caching."""

    def __init__(
        self,
        client: OpenMeteoClient,
        geocode_cache: TTLCache[GeocodeResponse],
        aqi_cache: TTLCache[AirQualityResponse],
    ) -> None:
        """Initialize service with Open-Meteo client and TTL caches."""
        self._client = client
        self._geocode_cache = geocode_cache
        self._aqi_cache = aqi_cache

    async def search_locations(self, query: str, limit: int) -> GeocodeResponse:
        """Search for matching cities/locations with TTL caching."""
        normalized_query = " ".join(query.strip().split())
        cache_key = f"{normalized_query.lower()}:{limit}"

        cached = await self._geocode_cache.get(cache_key)
        if cached is not None:
            return cached.model_copy(update={"cached": True})

        raw_results = await self._client.geocode(normalized_query, limit)
        results: list[GeocodeResult] = []
        for item in raw_results:
            if not isinstance(item, dict):
                continue
            lat = item.get("latitude")
            lon = item.get("longitude")
            name = item.get("name")
            if lat is None or lon is None or not name:
                continue
            results.append(
                GeocodeResult(
                    name=str(name),
                    country=str(item["country"]) if item.get("country") else None,
                    admin1=str(item["admin1"]) if item.get("admin1") else None,
                    latitude=float(lat),
                    longitude=float(lon),
                    timezone=str(item["timezone"]) if item.get("timezone") else None,
                )
            )

        response = GeocodeResponse(query=normalized_query, results=results, cached=False)
        await self._geocode_cache.set(cache_key, response)
        return response

    async def get_air_quality(
        self, latitude: float, longitude: float
    ) -> AirQualityResponse:
        """Return current AQI, pollutants, and 24-hour forecast with TTL caching."""
        rounded_lat = round(latitude, COORDINATE_CACHE_PRECISION)
        rounded_lon = round(longitude, COORDINATE_CACHE_PRECISION)
        cache_key = f"{rounded_lat:.2f}:{rounded_lon:.2f}"

        cached = await self._aqi_cache.get(cache_key)
        if cached is not None:
            return cached.model_copy(update={"cached": True})

        payload = await self._client.fetch_air_quality(latitude, longitude)
        current = payload.get("current") or {}
        hourly = payload.get("hourly") or {}

        forecast_points = self._parse_hourly_forecast(hourly)
        current_aqi = _safe_aqi(current.get("us_aqi"))
        if current_aqi is None:
            first_with_aqi = next(
                (p.us_aqi for p in forecast_points if p.us_aqi is not None), 0
            )
            current_aqi = first_with_aqi

        category, category_code, health_message = classify_us_aqi(current_aqi)
        pollutants = Pollutants(
            pm2_5=_safe_float(current.get("pm2_5")),
            pm10=_safe_float(current.get("pm10")),
            no2=_safe_float(current.get("nitrogen_dioxide")),
            o3=_safe_float(current.get("ozone")),
        )

        response = AirQualityResponse(
            latitude=float(payload.get("latitude", latitude)),
            longitude=float(payload.get("longitude", longitude)),
            timezone=str(payload.get("timezone", "UTC")),
            observed_at=str(current["time"]) if current.get("time") else None,
            us_aqi=current_aqi,
            category=category,
            category_code=category_code,  # type: ignore[arg-type]
            health_message=health_message,
            pollutants=pollutants,
            forecast_24h=forecast_points,
            forecast_summary=summarize_forecast(forecast_points),
            cached=False,
            disclaimer=MEDICAL_DISCLAIMER,
        )
        await self._aqi_cache.set(cache_key, response)
        return response

    def _parse_hourly_forecast(
        self, hourly: dict[str, Any]
    ) -> list[HourlyForecastPoint]:
        """Parse Open-Meteo hourly arrays into bounded HourlyForecastPoint items."""
        times = hourly.get("time") or []
        aqi_series = hourly.get("us_aqi") or []
        pm25_series = hourly.get("pm2_5") or []
        pm10_series = hourly.get("pm10") or []
        no2_series = hourly.get("nitrogen_dioxide") or []
        o3_series = hourly.get("ozone") or []

        points: list[HourlyForecastPoint] = []
        for idx, timestamp in enumerate(times[:FORECAST_HOURS]):
            aqi_val = _safe_aqi(aqi_series[idx]) if idx < len(aqi_series) else None
            point_category = classify_us_aqi(aqi_val)[0] if aqi_val is not None else None
            points.append(
                HourlyForecastPoint(
                    time=str(timestamp),
                    us_aqi=aqi_val,
                    category=point_category,
                    pm2_5=_safe_float(pm25_series[idx]) if idx < len(pm25_series) else None,
                    pm10=_safe_float(pm10_series[idx]) if idx < len(pm10_series) else None,
                    no2=_safe_float(no2_series[idx]) if idx < len(no2_series) else None,
                    o3=_safe_float(o3_series[idx]) if idx < len(o3_series) else None,
                )
            )
        return points
