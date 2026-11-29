"""Deterministic, rule-based advice used when no LLM provider is available."""

from typing import Final

from app.models.schemas import (
    AQICategory,
    AdvicePayload,
    AdviceTip,
    AirQualityResponse,
    CommuteMode,
    CookingFuel,
    DailyRoutineItem,
    HouseholdProfile,
    SustainableAlternativeTip,
)

DEFAULT_BEST_WINDOW: Final[str] = "13:00–16:00"
NIGHT_VENTILATION_WINDOW: Final[str] = "20:00–07:00"
RUSH_HOUR_WINDOW: Final[str] = "07:30–09:30 & 17:30–20:00"
WORK_FROM_HOME_RUSH_WINDOW: Final[str] = "08:00–10:00 & 17:00–20:00"

_SEVERE_CATEGORIES: Final[frozenset[AQICategory]] = frozenset(
    {AQICategory.UNHEALTHY, AQICategory.VERY_UNHEALTHY, AQICategory.HAZARDOUS}
)
_ELEVATED_CATEGORIES: Final[frozenset[AQICategory]] = _SEVERE_CATEGORIES | {
    AQICategory.UNHEALTHY_SENSITIVE
}

_COMMUTE_SWAPS: Final[dict[CommuteMode, SustainableAlternativeTip]] = {
    CommuteMode.CAR: SustainableAlternativeTip(
        focus_area="commute",
        action="Swap 2–3 solo car trips per week for metro/bus, carpooling, or combined errands.",
        reason="Cold-start winter car trips emit disproportionately high tailpipe NO2 and particulates.",
        impact="Estimated 25–50% cut in personal commute tailpipe emissions per swapped week.",
    ),
    CommuteMode.MOTORBIKE: SustainableAlternativeTip(
        focus_area="commute",
        action="Shift from motorbike to covered public transit on high-smog days and maintain clean engine tuning.",
        reason="Two-wheelers expose riders directly to exhaust plumes and emit higher unburned hydrocarbons.",
        impact="Estimated 40–65% lower personal exhaust inhalation and 30–50% lower per-trip emissions on transit days.",
    ),
    CommuteMode.PUBLIC_TRANSIT: SustainableAlternativeTip(
        focus_area="commute",
        action="Keep using public transit and pair first/last-mile walks with quieter residential streets.",
        reason="Shared transit replaces multiple private tailpipes per kilometer traveled.",
        impact="Estimated 55–75% lower per-passenger commute emissions compared to solo driving.",
    ),
    CommuteMode.WALK_CYCLE: SustainableAlternativeTip(
        focus_area="commute",
        action="Maintain zero-emission walking/cycling via backstreets, shifting to transit only during severe smog alerts.",
        reason="Active travel creates zero tailpipe pollution while side streets reduce direct exhaust inhalation.",
        impact="Near-zero direct tailpipe emissions; estimated 20–35% lower inhaled NO2 on side streets.",
    ),
    CommuteMode.MIXED: SustainableAlternativeTip(
        focus_area="commute",
        action="Prioritize rail/bus legs on high-AQI days and consolidate car trips to warm-engine batches.",
        reason="Replacing short cold-start drives delivers the largest emissions reduction per kilometer.",
        impact="Estimated 20–40% reduction in weekly commute emissions.",
    ),
}

_COOKING_SWAPS: Final[dict[CookingFuel, SustainableAlternativeTip]] = {
    CookingFuel.WOOD_COAL_BIOMASS: SustainableAlternativeTip(
        focus_area="cooking",
        action="Transition cooking tasks to an electric kettle, induction hotplate, or clean LPG burner where feasible.",
        reason="Solid biomass and coal release extreme indoor PM2.5, CO, and winter neighborhood smoke.",
        impact="Estimated 75–95% reduction in indoor cooking PM2.5 when replacing open wood/coal burning.",
    ),
    CookingFuel.NATURAL_GAS_LPG: SustainableAlternativeTip(
        focus_area="cooking",
        action="Run a vented exhaust hood (or lid-covered pots) and shift boiling/simmering to an electric kettle or induction plate.",
        reason="Gas flames release indoor NO2 and ultrafine particles, especially in closed winter kitchens.",
        impact="Estimated 35–65% lower indoor kitchen NO2 levels during meal prep.",
    ),
    CookingFuel.ELECTRIC_INDUCTION: SustainableAlternativeTip(
        focus_area="cooking",
        action="Keep using electric/induction cooking with lids on pans and run the range hood during high-heat frying.",
        reason="Electric induction avoids combustion NO2; lids and hoods capture cooking oil aerosols.",
        impact="Near-zero combustion NO2 indoors and estimated 40–65% lower cooking aerosol buildup.",
    ),
}

_HABITS_SWAP: Final[SustainableAlternativeTip] = SustainableAlternativeTip(
    focus_area="habits",
    action="Never burn yard waste or trash in winter, and batch laundry/errands to reduce local energy and traffic peaks.",
    reason="Open burning and peak evening demand worsen neighborhood winter smog inversions.",
    impact="Prevents acute local smoke spikes (estimated 50–80% less backyard particulate output).",
)


def build_fallback_advice(
    air_quality: AirQualityResponse, profile: HouseholdProfile
) -> AdvicePayload:
    """Generate deterministic rule-based advice tailored to AQI category and profile."""
    category = air_quality.category
    best_window = air_quality.forecast_summary.best_window or DEFAULT_BEST_WINDOW
    has_vulnerable = (
        profile.has_children or profile.has_elderly or profile.has_sensitive_members
    )

    return AdvicePayload(
        summary=_build_summary(category, best_window),
        daily_routine=_build_routine_for_category(
            category, best_window, profile.work_from_home, has_vulnerable
        ),
        indoor_hacks=_build_indoor_hacks(category, profile, has_vulnerable),
        sustainable_alternatives=_build_sustainable_alternatives(profile),
    )


def _build_summary(category: AQICategory, best_window: str) -> str:
    """Return a one-paragraph summary for the AQI category."""
    summaries: dict[AQICategory, str] = {
        AQICategory.GOOD: (
            "Air quality is Good today. It is a great window for outdoor activity, "
            "brief cross-ventilation, and low-emission travel."
        ),
        AQICategory.MODERATE: (
            "Air quality is Moderate. Most daily routines can proceed normally, while "
            "sensitive household members should favor cleaner midday hours."
        ),
        AQICategory.UNHEALTHY_SENSITIVE: (
            "Air quality is Unhealthy for Sensitive Groups. Shift outdoor exercise to "
            f"the cleanest window ({best_window}) and keep indoor air filtered."
        ),
        AQICategory.UNHEALTHY: (
            "Air quality is Unhealthy due to elevated urban pollution. Minimize outdoor "
            "exertion, protect indoor air, and use well-fitted filtration during essential trips."
        ),
        AQICategory.VERY_UNHEALTHY: (
            "Very Unhealthy smog conditions detected. Keep vulnerable family members indoors, "
            "seal drafty openings, and postpone non-essential outdoor trips."
        ),
        AQICategory.HAZARDOUS: (
            "Hazardous air quality alert. Stay indoors in a clean-air room, avoid outdoor "
            "exertion completely, and eliminate indoor smoke or combustion sources."
        ),
    }
    return summaries[category]


def _build_routine_for_category(
    category: AQICategory,
    best_window: str,
    work_from_home: bool,
    has_vulnerable: bool,
) -> list[DailyRoutineItem]:
    """Build deterministic time-windowed daily routine items by AQI severity."""
    severe = category in _SEVERE_CATEGORIES
    elevated = category in _ELEVATED_CATEGORIES

    if category == AQICategory.GOOD:
        outdoor_action = "Schedule outdoor play, brisk walks, or exercise freely."
        outdoor_impact = "Estimated near-baseline respiratory exposure during normal outdoor activity."
        vent_action = "Cross-ventilate rooms for 15–20 minutes during midday."
        vent_impact = "Estimated 40–60% reduction in indoor CO2 and stale cooking odors."
    elif category == AQICategory.MODERATE:
        outdoor_action = (
            f"Keep vigorous outdoor activity focused around {best_window}."
            if has_vulnerable
            else f"Normal outdoor activity is fine; favor {best_window} for long workouts."
        )
        outdoor_impact = "Estimated 10–25% lower inhaled particulate load compared to rush-hour windows."
        vent_action = f"Open opposite windows for 10–15 minutes during {best_window} only."
        vent_impact = "Estimated 30–50% indoor CO2 refresh while limiting peak traffic particle entry."
    elif category == AQICategory.UNHEALTHY_SENSITIVE:
        outdoor_action = (
            f"Move children, elderly, or asthma-sensitive routines indoors; short calm walks only in {best_window}."
            if has_vulnerable
            else f"Shorten intense outdoor workouts and schedule essential outdoor errands in {best_window}."
        )
        outdoor_impact = "Estimated 25–45% reduction in cumulative PM2.5 dose by avoiding peak smog hours."
        vent_action = f"Limit window opening to 5–10 minutes during {best_window}, then close tightly."
        vent_impact = "Estimated 20–35% less outdoor smog infiltration versus leaving windows cracked all day."
    else:
        outdoor_action = "Replace outdoor exercise with indoor stretching or calm play; stay indoors as much as possible."
        outdoor_impact = "Estimated 50–75% lower acute PM2.5 exposure compared to outdoor exertion."
        vent_action = "Keep windows and exterior doors closed during winter inversion peaks; rely on indoor filtration."
        vent_impact = "Estimated 35–60% lower indoor particle buildup compared to unsealed natural ventilation."

    if work_from_home:
        commute_window = WORK_FROM_HOME_RUSH_WINDOW
        commute_action = (
            "Avoid rush-hour errands while working from home; batch any necessary trip into "
            f"{best_window}."
        )
        commute_impact = "Estimated 30–50% lower roadside NO2 and PM2.5 exposure by skipping peak traffic."
    elif severe:
        commute_window = RUSH_HOUR_WINDOW
        commute_action = (
            "Wear a well-fitted N95/KN95 respirator outdoors and keep vehicle vents on recirculate."
        )
        commute_impact = "Estimated 70–90% reduction in inhaled fine particles with proper mask seal."
    elif elevated:
        commute_window = RUSH_HOUR_WINDOW
        commute_action = (
            "Travel along side streets away from heavy diesel corridors and keep a well-fitted mask handy."
        )
        commute_impact = "Estimated 20–40% lower near-road black carbon and NO2 exposure."
    else:
        commute_window = RUSH_HOUR_WINDOW
        commute_action = "Commute along tree-lined or lower-traffic routes when possible."
        commute_impact = "Estimated 10–20% lower roadside exhaust exposure."

    return [
        DailyRoutineItem(
            time_window=best_window,
            activity_type="outdoor_activity",
            action=outdoor_action,
            reason=f"Forecast shows {best_window} has the lowest hourly pollution concentration.",
            impact=outdoor_impact,
        ),
        DailyRoutineItem(
            time_window=commute_window,
            activity_type="commute",
            action=commute_action,
            reason="Winter inversions and rush-hour emissions trap pollutants near street level.",
            impact=commute_impact,
        ),
        DailyRoutineItem(
            time_window=NIGHT_VENTILATION_WINDOW,
            activity_type="ventilation",
            action=vent_action,
            reason="Cold night air traps smoke and vehicle exhaust close to the ground.",
            impact=vent_impact,
        ),
    ]


def _build_indoor_hacks(
    category: AQICategory, profile: HouseholdProfile, has_vulnerable: bool
) -> list[AdviceTip]:
    """Generate practical indoor air quality hacks based on purifier and household state."""
    tips: list[AdviceTip] = []

    if profile.has_air_purifier:
        speed_note = (
            "medium-high fan speed continuously"
            if category in _ELEVATED_CATEGORIES
            else "auto or low-medium mode"
        )
        tips.append(
            AdviceTip(
                action=f"Run your HEPA purifier on {speed_note} in the main sleeping/living room with doors closed.",
                reason="True HEPA media captures fine PM2.5 particles most effectively in an enclosed room.",
                impact="Estimated 50–80% reduction in indoor PM2.5 within 1–2 hours (depends on CADR and room size).",
            )
        )
    else:
        tips.append(
            AdviceTip(
                action="Create a clean-air room: seal window gaps with weatherstripping or damp towels during smog peaks.",
                reason="Winter smog seeps through window frames and door cracks even when shut.",
                impact="Estimated 20–40% reduction in outdoor particle infiltration; pairing with a DIY MERV-13 box fan can add 40–60% removal.",
            )
        )

    tips.append(
        AdviceTip(
            action="Damp-mop hard floors and wipe surfaces with a microfiber cloth instead of dry sweeping.",
            reason="Dry sweeping and un-filtered vacuuming resuspend settled dust and soot into breathing height.",
            impact="Estimated 25–45% less resuspended coarse PM10 dust indoors (qualitative estimate).",
        )
    )

    if has_vulnerable:
        tips.append(
            AdviceTip(
                action="Avoid candles, incense, aerosol sprays, and indoor smoking; keep rescue inhalers accessible if prescribed.",
                reason="Children, older adults, and sensitive lungs react strongly to combined indoor + outdoor particulates.",
                impact="Estimated 30–50% fewer indoor PM2.5 spikes that trigger coughing or airway irritation.",
            )
        )
    else:
        tips.append(
            AdviceTip(
                action="Skip incense, scented candles, and harsh aerosol sprays while outdoor air is stagnant.",
                reason="Indoor combustion and fragrances add ultrafine particles and VOCs when ventilation is limited.",
                impact="Estimated 25–45% reduction in avoidable indoor particulate peaks.",
            )
        )

    return tips


def _build_sustainable_alternatives(
    profile: HouseholdProfile,
) -> list[SustainableAlternativeTip]:
    """Return lower-emission commute, cooking, and habit swaps for the household."""
    return [
        _COMMUTE_SWAPS[profile.commute_mode],
        _COOKING_SWAPS[profile.cooking_fuel],
        _HABITS_SWAP,
    ]
