"""Strict Pydantic v2 schemas for requests, domain objects, and responses."""

from enum import Enum
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.config import (
    MAX_LATITUDE,
    MAX_LONGITUDE,
    MAX_US_AQI,
    MIN_LATITUDE,
    MIN_LONGITUDE,
)
from app.security import sanitize_prompt_text


class AQICategory(str, Enum):
    """US EPA Air Quality Index categories."""

    GOOD = "Good"
    MODERATE = "Moderate"
    UNHEALTHY_SENSITIVE = "Unhealthy for Sensitive Groups"
    UNHEALTHY = "Unhealthy"
    VERY_UNHEALTHY = "Very Unhealthy"
    HAZARDOUS = "Hazardous"


class CommuteMode(str, Enum):
    """Primary commuting mode for a household member."""

    CAR = "car"
    MOTORBIKE = "motorbike"
    PUBLIC_TRANSIT = "public_transit"
    WALK_CYCLE = "walk_cycle"
    MIXED = "mixed"


class CookingFuel(str, Enum):
    """Primary indoor cooking fuel used in the household."""

    ELECTRIC_INDUCTION = "electric_induction"
    NATURAL_GAS_LPG = "natural_gas_lpg"
    WOOD_COAL_BIOMASS = "wood_coal_biomass"


class GeocodeResult(BaseModel):
    """A single geocoded city/location match."""

    model_config = ConfigDict(extra="forbid")

    name: str
    country: str | None = None
    admin1: str | None = None
    latitude: float = Field(..., ge=MIN_LATITUDE, le=MAX_LATITUDE)
    longitude: float = Field(..., ge=MIN_LONGITUDE, le=MAX_LONGITUDE)
    timezone: str | None = None


class GeocodeResponse(BaseModel):
    """Response payload for city geocoding lookups."""

    model_config = ConfigDict(extra="forbid")

    query: str
    results: list[GeocodeResult]
    cached: bool = False


class Pollutants(BaseModel):
    """Current concentration values for key urban pollutants (ug/m3)."""

    model_config = ConfigDict(extra="forbid")

    pm2_5: float | None = Field(default=None, ge=0.0)
    pm10: float | None = Field(default=None, ge=0.0)
    no2: float | None = Field(default=None, ge=0.0)
    o3: float | None = Field(default=None, ge=0.0)


class HourlyForecastPoint(BaseModel):
    """Single hourly air quality forecast point."""

    model_config = ConfigDict(extra="forbid")

    time: str
    us_aqi: int | None = Field(default=None, ge=0, le=MAX_US_AQI)
    category: AQICategory | None = None
    pm2_5: float | None = Field(default=None, ge=0.0)
    pm10: float | None = Field(default=None, ge=0.0)
    no2: float | None = Field(default=None, ge=0.0)
    o3: float | None = Field(default=None, ge=0.0)


class ForecastSummary(BaseModel):
    """Summary metrics derived from the next 24-hour forecast."""

    model_config = ConfigDict(extra="forbid")

    peak_aqi: int | None = Field(default=None, ge=0, le=MAX_US_AQI)
    peak_time: str | None = None
    lowest_aqi: int | None = Field(default=None, ge=0, le=MAX_US_AQI)
    best_window: str | None = None
    trend: Literal["improving", "worsening", "steady", "unknown"] = "unknown"


class AirQualityResponse(BaseModel):
    """Current air quality status, pollutant breakdown, and 24h forecast."""

    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(..., ge=MIN_LATITUDE, le=MAX_LATITUDE)
    longitude: float = Field(..., ge=MIN_LONGITUDE, le=MAX_LONGITUDE)
    timezone: str
    observed_at: str | None = None
    us_aqi: int = Field(..., ge=0, le=MAX_US_AQI)
    category: AQICategory
    category_code: Literal[
        "good", "moderate", "usg", "unhealthy", "very_unhealthy", "hazardous"
    ]
    health_message: str
    pollutants: Pollutants
    forecast_24h: list[HourlyForecastPoint]
    forecast_summary: ForecastSummary
    cached: bool = False
    disclaimer: str


class HouseholdProfile(BaseModel):
    """Household vulnerabilities and daily lifestyle factors."""

    model_config = ConfigDict(extra="forbid")

    has_children: bool = False
    has_elderly: bool = False
    has_sensitive_members: bool = False
    commute_mode: CommuteMode = CommuteMode.PUBLIC_TRANSIT
    cooking_fuel: CookingFuel = CookingFuel.NATURAL_GAS_LPG
    work_from_home: bool = False
    has_air_purifier: bool = False


class AdviceRequest(BaseModel):
    """Request payload for tailored air quality and sustainability advice."""

    model_config = ConfigDict(extra="forbid")

    latitude: float = Field(..., ge=MIN_LATITUDE, le=MAX_LATITUDE)
    longitude: float = Field(..., ge=MIN_LONGITUDE, le=MAX_LONGITUDE)
    location_name: str = Field(default="Your area", min_length=1, max_length=100)
    profile: HouseholdProfile

    @field_validator("location_name")
    @classmethod
    def _sanitize_location_name(cls, value: str) -> str:
        """Sanitize location name to remove control characters and injection patterns."""
        return sanitize_prompt_text(value, max_length=80, fallback="Your area")


class DailyRoutineItem(BaseModel):
    """A time-windowed action item for daily planning."""

    model_config = ConfigDict(extra="forbid")

    time_window: str = Field(..., min_length=2, max_length=60)
    activity_type: Literal["outdoor_activity", "commute", "ventilation", "indoor_care"]
    action: str = Field(..., min_length=3, max_length=360)
    reason: str = Field(..., min_length=3, max_length=360)
    impact: str = Field(..., min_length=3, max_length=260)


class AdviceTip(BaseModel):
    """A practical indoor or habit recommendation with reason and impact."""

    model_config = ConfigDict(extra="forbid")

    action: str = Field(..., min_length=3, max_length=360)
    reason: str = Field(..., min_length=3, max_length=360)
    impact: str = Field(..., min_length=3, max_length=260)


class SustainableAlternativeTip(AdviceTip):
    """A lower-emission swap tailored to commute, cooking, or daily habits."""

    model_config = ConfigDict(extra="forbid")

    focus_area: Literal["commute", "cooking", "habits"]


class AdvicePayload(BaseModel):
    """Strict structured JSON schema expected from Gemini."""

    model_config = ConfigDict(extra="forbid")

    summary: str = Field(..., min_length=5, max_length=450)
    daily_routine: list[DailyRoutineItem] = Field(..., min_length=3, max_length=6)
    indoor_hacks: list[AdviceTip] = Field(..., min_length=3, max_length=6)
    sustainable_alternatives: list[SustainableAlternativeTip] = Field(
        ..., min_length=3, max_length=6
    )


class AdviceResponse(AdvicePayload):
    """Complete advice response returned to the client."""

    model_config = ConfigDict(extra="forbid")

    aqi_category: AQICategory
    us_aqi: int = Field(..., ge=0, le=MAX_US_AQI)
    source: Literal["groq", "gemini", "fallback"]
    cached: bool = False
    disclaimer: str


class HealthResponse(BaseModel):
    """Health check response for Cloud Run probes."""

    model_config = ConfigDict(extra="forbid")

    status: Literal["ok"] = "ok"
    app: str
    version: str
    gemini_configured: bool
    llm_provider: Literal["groq", "gemini"] = "groq"
    llm_configured: bool = False
    timestamp: str
