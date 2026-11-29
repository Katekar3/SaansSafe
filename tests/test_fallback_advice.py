"""Tests for the deterministic rule-based advice engine."""

import pytest

from app.models.schemas import (
    AQICategory,
    AirQualityResponse,
    CommuteMode,
    CookingFuel,
    HouseholdProfile,
)
from app.services.fallback_advice import (
    DEFAULT_BEST_WINDOW,
    WORK_FROM_HOME_RUSH_WINDOW,
    build_fallback_advice,
)


@pytest.mark.parametrize("category", list(AQICategory))
@pytest.mark.parametrize("commute", list(CommuteMode))
@pytest.mark.parametrize("fuel", list(CookingFuel))
def test_every_combination_yields_valid_advice(
    category: AQICategory,
    commute: CommuteMode,
    fuel: CookingFuel,
    sample_air_quality_response: AirQualityResponse,
    sample_profile: HouseholdProfile,
) -> None:
    """All category, commute and fuel combinations must pass schema validation."""
    air_quality = sample_air_quality_response.model_copy(update={"category": category})
    profile = sample_profile.model_copy(update={"commute_mode": commute, "cooking_fuel": fuel})
    payload = build_fallback_advice(air_quality, profile)
    assert len(payload.daily_routine) == 3
    assert len(payload.indoor_hacks) == 3
    assert [tip.focus_area for tip in payload.sustainable_alternatives] == [
        "commute",
        "cooking",
        "habits",
    ]


def test_sensitive_category_summary_mentions_best_window(
    sample_air_quality_response: AirQualityResponse,
    sample_profile: HouseholdProfile,
) -> None:
    """The summary should point to the forecast's cleanest window."""
    air_quality = sample_air_quality_response.model_copy(
        update={"category": AQICategory.UNHEALTHY_SENSITIVE}
    )
    payload = build_fallback_advice(air_quality, sample_profile)
    assert "12:00–14:00" in payload.summary


def test_missing_best_window_uses_default(
    sample_air_quality_response: AirQualityResponse,
    sample_profile: HouseholdProfile,
) -> None:
    """Without a forecast window the engine falls back to a sensible default."""
    forecast = sample_air_quality_response.forecast_summary.model_copy(
        update={"best_window": None}
    )
    air_quality = sample_air_quality_response.model_copy(update={"forecast_summary": forecast})
    payload = build_fallback_advice(air_quality, sample_profile)
    assert payload.daily_routine[0].time_window == DEFAULT_BEST_WINDOW


def test_severe_air_recommends_respirator_for_commuters(
    sample_air_quality_response: AirQualityResponse,
    sample_profile: HouseholdProfile,
) -> None:
    """Unhealthy air and an outside commute should recommend a fitted respirator."""
    profile = sample_profile.model_copy(update={"work_from_home": False})
    payload = build_fallback_advice(sample_air_quality_response, profile)
    assert "N95" in payload.daily_routine[1].action


def test_work_from_home_uses_rush_hour_avoidance(
    sample_air_quality_response: AirQualityResponse,
    sample_profile: HouseholdProfile,
) -> None:
    """Remote workers get a rush-hour avoidance window instead of commute gear advice."""
    profile = sample_profile.model_copy(update={"work_from_home": True})
    payload = build_fallback_advice(sample_air_quality_response, profile)
    assert payload.daily_routine[1].time_window == WORK_FROM_HOME_RUSH_WINDOW


def test_purifier_ownership_changes_indoor_tip(
    sample_air_quality_response: AirQualityResponse,
    sample_profile: HouseholdProfile,
) -> None:
    """Households with a purifier are told to run it; others get a clean-air-room tip."""
    with_purifier = build_fallback_advice(
        sample_air_quality_response, sample_profile.model_copy(update={"has_air_purifier": True})
    )
    without_purifier = build_fallback_advice(
        sample_air_quality_response, sample_profile.model_copy(update={"has_air_purifier": False})
    )
    assert "HEPA purifier" in with_purifier.indoor_hacks[0].action
    assert "clean-air room" in without_purifier.indoor_hacks[0].action
