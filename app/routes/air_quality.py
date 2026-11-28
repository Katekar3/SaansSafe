"""HTTP endpoints for city geocoding and live air quality data."""

from fastapi import APIRouter, Depends, HTTPException, Query, status

from app.config import (
    DEFAULT_GEOCODE_LIMIT,
    MAX_GEOCODE_LIMIT,
    MAX_LATITUDE,
    MAX_LONGITUDE,
    MIN_LATITUDE,
    MIN_LONGITUDE,
)
from app.dependencies import enforce_rate_limit, get_aqi_service
from app.models.schemas import AirQualityResponse, GeocodeResponse
from app.security import sanitize_prompt_text
from app.services.aqi_service import AQIService

router = APIRouter(prefix="/api/v1", tags=["air-quality"])


@router.get(
    "/geocode",
    response_model=GeocodeResponse,
    dependencies=[Depends(enforce_rate_limit)],
)
async def geocode_city(
    q: str = Query(..., min_length=2, max_length=100, description="City or place name"),
    limit: int = Query(
        default=DEFAULT_GEOCODE_LIMIT,
        ge=1,
        le=MAX_GEOCODE_LIMIT,
        description="Maximum number of matches",
    ),
    aqi_service: AQIService = Depends(get_aqi_service),
) -> GeocodeResponse:
    """Geocode a city query via Open-Meteo and return matching coordinates."""
    cleaned_query = sanitize_prompt_text(q, max_length=100, fallback="")
    if len(cleaned_query) < 2:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Please enter at least 2 valid characters for the city name.",
        )
    return await aqi_service.search_locations(cleaned_query, limit)


@router.get(
    "/air-quality",
    response_model=AirQualityResponse,
    dependencies=[Depends(enforce_rate_limit)],
)
async def get_air_quality(
    lat: float = Query(..., ge=MIN_LATITUDE, le=MAX_LATITUDE, description="Latitude"),
    lon: float = Query(..., ge=MIN_LONGITUDE, le=MAX_LONGITUDE, description="Longitude"),
    aqi_service: AQIService = Depends(get_aqi_service),
) -> AirQualityResponse:
    """Fetch current US AQI, pollutants, and 24-hour forecast for coordinates."""
    return await aqi_service.get_air_quality(lat, lon)
