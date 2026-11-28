"""Shared test fixtures and mock payloads."""

from typing import Any

import pytest

from app.config import Settings
from app.models.schemas import (
    AQICategory,
    AirQualityResponse,
    CommuteMode,
    CookingFuel,
    ForecastSummary,
    GeminiAdvicePayload,
    HouseholdProfile,
    HourlyForecastPoint,
    Pollutants,
)


@pytest.fixture
def test_settings() -> Settings:
    """Return isolated test Settings with no real external secrets."""
    return Settings(
        environment="test",
        gemini_api_key=None,
        groq_api_key=None,
        rate_limit_requests=20,
        rate_limit_window_seconds=60,
        http_retry_backoff_seconds=0.05,
    )


@pytest.fixture
def sample_geocode_payload() -> dict[str, Any]:
    """Return a mock Open-Meteo geocoding JSON payload."""
    return {
        "results": [
            {
                "id": 1172451,
                "name": "Lahore",
                "latitude": 31.558,
                "longitude": 74.3507,
                "country": "Pakistan",
                "admin1": "Punjab",
                "timezone": "Asia/Karachi",
            }
        ]
    }


@pytest.fixture
def sample_open_meteo_aqi_payload() -> dict[str, Any]:
    """Return a mock Open-Meteo air quality payload covering 24 hours."""
    times = [f"2026-11-27T{hour:02d}:00" for hour in range(24)]
    aqi_values = [
        210, 205, 195, 185, 175, 165,
        155, 160, 170, 165, 145, 130,
        118, 112, 115, 125, 145, 170,
        195, 215, 225, 220, 210, 200,
    ]
    return {
        "latitude": 31.55,
        "longitude": 74.35,
        "timezone": "Asia/Karachi",
        "current": {
            "time": "2026-11-27T17:00",
            "us_aqi": 182,
            "pm2_5": 116.4,
            "pm10": 178.2,
            "nitrogen_dioxide": 64.5,
            "ozone": 42.1,
        },
        "hourly": {
            "time": times,
            "us_aqi": aqi_values,
            "pm2_5": [round(val * 0.6, 1) for val in aqi_values],
            "pm10": [round(val * 0.9, 1) for val in aqi_values],
            "nitrogen_dioxide": [45.0] * 24,
            "ozone": [35.0] * 24,
        },
    }


@pytest.fixture
def sample_air_quality_response() -> AirQualityResponse:
    """Return a validated AirQualityResponse for service unit tests."""
    return AirQualityResponse(
        latitude=31.55,
        longitude=74.35,
        timezone="Asia/Karachi",
        observed_at="2026-11-27T17:00",
        us_aqi=182,
        category=AQICategory.UNHEALTHY,
        category_code="unhealthy",
        health_message="Everyone may begin to experience health effects.",
        pollutants=Pollutants(pm2_5=116.4, pm10=178.2, no2=64.5, o3=42.1),
        forecast_24h=[
            HourlyForecastPoint(
                time="2026-11-27T12:00",
                us_aqi=118,
                category=AQICategory.UNHEALTHY_SENSITIVE,
                pm2_5=70.0,
            ),
            HourlyForecastPoint(
                time="2026-11-27T13:00",
                us_aqi=112,
                category=AQICategory.UNHEALTHY_SENSITIVE,
                pm2_5=67.0,
            ),
            HourlyForecastPoint(
                time="2026-11-27T14:00",
                us_aqi=115,
                category=AQICategory.UNHEALTHY_SENSITIVE,
                pm2_5=69.0,
            ),
        ],
        forecast_summary=ForecastSummary(
            peak_aqi=225,
            peak_time="2026-11-27T20:00",
            lowest_aqi=112,
            best_window="12:00–14:00",
            trend="worsening",
        ),
        cached=False,
        disclaimer="General guidance only — not medical advice.",
    )


@pytest.fixture
def sample_profile() -> HouseholdProfile:
    """Return a representative household profile."""
    return HouseholdProfile(
        has_children=True,
        has_elderly=False,
        has_sensitive_members=True,
        commute_mode=CommuteMode.CAR,
        cooking_fuel=CookingFuel.NATURAL_GAS_LPG,
        work_from_home=False,
        has_air_purifier=True,
    )


@pytest.fixture
def sample_gemini_payload() -> GeminiAdvicePayload:
    """Return a valid structured GeminiAdvicePayload."""
    return GeminiAdvicePayload.model_validate(
        {
            "summary": "Unhealthy winter smog today; protect sensitive lungs indoors and run HEPA filtration.",
            "daily_routine": [
                {
                    "time_window": "12:00–14:00",
                    "activity_type": "outdoor_activity",
                    "action": "Keep outdoor errands brief during the midday dip and skip vigorous outdoor play.",
                    "reason": "PM2.5 dips slightly around midday when daytime mixing rises.",
                    "impact": "Estimated 25–40% lower particle dose compared to evening rush hour.",
                },
                {
                    "time_window": "08:00–09:30 & 17:30–19:30",
                    "activity_type": "commute",
                    "action": "Set car ventilation to recirculate and keep N95 masks ready for walking segments.",
                    "reason": "Traffic corridors peak in NO2 and fine soot during winter inversions.",
                    "impact": "Estimated 45–70% lower in-cabin PM2.5 inhalation.",
                },
                {
                    "time_window": "19:00–07:00",
                    "activity_type": "ventilation",
                    "action": "Keep exterior windows closed overnight while cold smog settles.",
                    "reason": "Nighttime temperature inversions trap woodsmoke and exhaust at street level.",
                    "impact": "Estimated 35–55% less outdoor particle infiltration overnight.",
                },
            ],
            "indoor_hacks": [
                {
                    "action": "Run your HEPA air purifier continuously on medium-high in the family bedroom.",
                    "reason": "Children and asthma-sensitive members need cleaner sleeping air for 8+ hours.",
                    "impact": "Estimated 50–80% reduction in indoor PM2.5 with doors closed.",
                },
                {
                    "action": "Use damp mopping instead of dry sweeping on hard floors.",
                    "reason": "Dry sweeping kicks settled winter soot back into breathing height.",
                    "impact": "Estimated 25–40% less resuspended indoor PM10.",
                },
                {
                    "action": "Avoid candles, incense, and aerosol sprays while windows remain closed.",
                    "reason": "Indoor combustion adds fine particles on top of outdoor smog.",
                    "impact": "Estimated 30–50% fewer indoor particulate spikes.",
                },
            ],
            "sustainable_alternatives": [
                {
                    "focus_area": "commute",
                    "action": "Combine errands or carpool twice a week instead of solo cold-start drives.",
                    "reason": "Cold engines emit disproportionately high winter particulates.",
                    "impact": "Estimated 25–40% reduction in weekly personal commute emissions.",
                },
                {
                    "focus_area": "cooking",
                    "action": "Run your range hood while cooking and use an electric kettle for boiling water.",
                    "reason": "Gas burners add indoor NO2 and ultrafine particles in closed kitchens.",
                    "impact": "Estimated 35–60% lower indoor kitchen NO2 concentrations.",
                },
                {
                    "focus_area": "habits",
                    "action": "Never burn dry leaves or household waste and shift high-draw chores off peak evening hours.",
                    "reason": "Open burning creates immediate neighborhood PM2.5 plumes.",
                    "impact": "Estimated 50–80% reduction in local backyard smoke output.",
                },
            ],
        }
    )
