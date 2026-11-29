"""Unit tests for AdviceService (Gemini success, bad JSON, timeout, caching, and fallback)."""

import logging
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from google.genai import errors as genai_errors
from pydantic import SecretStr
import pytest

from app.cache import TTLCache
from app.clients.gemini import GeminiAdviceClient, GeminiClientError, GeminiTimeoutError
from app.clients.groq import GroqAdviceClient, GroqClientError
from app.clients.llm_interface import LLMClientError
from app.config import MEDICAL_DISCLAIMER, Settings
from app.models.schemas import (
    AQICategory,
    AdviceRequest,
    AirQualityResponse,
    CommuteMode,
    CookingFuel,
    AdvicePayload,
    HouseholdProfile,
)
from app.services.advice_service import (
    AdviceService,
    build_advice_cache_key,
    build_fallback_advice,
)
from app.services.aqi_service import AQIService


@pytest.mark.parametrize("category", list(AQICategory))
def test_fallback_advice_covers_all_categories(
    category: AQICategory,
    sample_air_quality_response: AirQualityResponse,
    sample_profile: HouseholdProfile,
) -> None:
    """Deterministic fallback must produce valid AdvicePayload for every AQI category."""
    aqi_snapshot = sample_air_quality_response.model_copy(update={"category": category})
    profile = sample_profile.model_copy(
        update={
            "has_air_purifier": False,
            "work_from_home": True,
            "commute_mode": CommuteMode.MOTORBIKE,
            "cooking_fuel": CookingFuel.WOOD_COAL_BIOMASS,
        }
    )
    payload = build_fallback_advice(aqi_snapshot, profile)
    assert len(payload.daily_routine) >= 3
    assert len(payload.indoor_hacks) >= 3
    assert len(payload.sustainable_alternatives) == 3
    assert all(tip.impact for tip in payload.daily_routine)
    assert all(tip.impact for tip in payload.indoor_hacks)
    assert all(tip.impact for tip in payload.sustainable_alternatives)


@pytest.mark.asyncio
async def test_advice_service_gemini_success_and_caching(
    sample_air_quality_response: AirQualityResponse,
    sample_profile: HouseholdProfile,
    sample_gemini_payload: AdvicePayload,
) -> None:
    """AdviceService should return Gemini advice and cache by (AQI category + profile)."""
    mock_aqi = AsyncMock(spec=AQIService)
    mock_aqi.get_air_quality.return_value = sample_air_quality_response

    mock_gemini = AsyncMock(spec=GeminiAdviceClient)
    mock_gemini.name = "gemini"
    mock_gemini.is_configured = True
    mock_gemini.generate_structured_advice.return_value = sample_gemini_payload

    service = AdviceService(
        aqi_service=mock_aqi,
        primary_client=mock_gemini,
        advice_cache=TTLCache[AdvicePayload](ttl_seconds=1800),
    )

    request = AdviceRequest(
        latitude=31.55,
        longitude=74.35,
        location_name="Lahore",
        profile=sample_profile,
    )

    first = await service.get_advice(request)
    second = await service.get_advice(
        AdviceRequest(
            latitude=31.56,
            longitude=74.36,
            location_name="Nearby District",
            profile=sample_profile,
        )
    )

    assert first.source == "gemini"
    assert first.cached is False
    assert first.disclaimer == MEDICAL_DISCLAIMER
    assert second.source == "gemini"
    assert second.cached is True
    assert mock_gemini.generate_structured_advice.await_count == 1


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "gemini_exception",
    [
        GeminiClientError("Gemini response failed schema validation"),
        GeminiTimeoutError("Gemini request timed out"),
    ],
)
async def test_advice_service_falls_back_on_bad_json_or_timeout(
    gemini_exception: Exception,
    sample_air_quality_response: AirQualityResponse,
    sample_profile: HouseholdProfile,
) -> None:
    """Gemini errors or timeouts must cleanly trigger deterministic fallback."""
    mock_aqi = AsyncMock(spec=AQIService)
    mock_aqi.get_air_quality.return_value = sample_air_quality_response

    mock_gemini = AsyncMock(spec=GeminiAdviceClient)
    mock_gemini.name = "gemini"
    mock_gemini.is_configured = True
    mock_gemini.generate_structured_advice.side_effect = gemini_exception

    service = AdviceService(
        aqi_service=mock_aqi,
        primary_client=mock_gemini,
        advice_cache=TTLCache[AdvicePayload](ttl_seconds=1800),
    )

    result = await service.get_advice(
        AdviceRequest(
            latitude=31.55,
            longitude=74.35,
            location_name="Lahore",
            profile=sample_profile,
        )
    )

    assert result.source == "fallback"
    assert result.cached is False
    assert result.aqi_category == AQICategory.UNHEALTHY
    assert result.disclaimer == MEDICAL_DISCLAIMER
    assert len(result.daily_routine) >= 3


@pytest.mark.asyncio
async def test_gemini_client_handles_bad_json_and_timeout(
    test_settings: Settings,
) -> None:
    """GeminiAdviceClient itself must raise GeminiClientError on bad JSON and GeminiTimeoutError on timeout."""
    
    settings = test_settings.model_copy(
        update={"gemini_api_key": SecretStr("dummy-test-key"), "gemini_timeout_seconds": 0.6}
    )
    client = GeminiAdviceClient(settings=settings)

    bad_response = SimpleNamespace(text="{not valid json")
    mock_generate = AsyncMock(return_value=bad_response)
    client._client = SimpleNamespace(  # type: ignore[assignment]
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=mock_generate))
    )

    with pytest.raises(GeminiClientError):
        await client.generate_structured_advice("system", "prompt")

    timeout_generate = AsyncMock(side_effect=TimeoutError())
    client._client = SimpleNamespace(  # type: ignore[assignment]
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=timeout_generate))
    )
    with pytest.raises(GeminiTimeoutError):
        await client.generate_structured_advice("system", "prompt")


def test_advice_cache_key_changes_with_category_or_profile(
    sample_profile: HouseholdProfile,
) -> None:
    """Cache key hash must differ if either AQI category or profile changes."""
    base_key = build_advice_cache_key(AQICategory.UNHEALTHY, sample_profile)
    diff_cat = build_advice_cache_key(AQICategory.MODERATE, sample_profile)
    diff_prof = build_advice_cache_key(
        AQICategory.UNHEALTHY,
        sample_profile.model_copy(update={"has_air_purifier": False}),
    )
    assert base_key != diff_cat
    assert base_key != diff_prof


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "error_cls"),
    [
        (503, genai_errors.ServerError),
        (429, genai_errors.ClientError),
    ],
)
async def test_gemini_client_retries_503_and_429_with_exponential_backoff(
    status_code: int,
    error_cls: type[genai_errors.APIError],
    test_settings: Settings,
    sample_gemini_payload: AdvicePayload,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """GeminiAdviceClient retries 503 and 429 up to 2 times (1s, 2s) and logs status code."""
    settings = test_settings.model_copy(update={"gemini_api_key": SecretStr("dummy-test-key")})
    client = GeminiAdviceClient(settings=settings)

    api_error = error_cls(status_code, {"error": {"message": "busy", "status": "UNAVAILABLE"}})
    ok_response = SimpleNamespace(text=sample_gemini_payload.model_dump_json())
    mock_generate = AsyncMock(side_effect=[api_error, api_error, ok_response])
    client._client = SimpleNamespace(  # type: ignore[assignment]
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=mock_generate))
    )

    with (
        caplog.at_level(logging.WARNING),
        patch("app.clients.gemini.asyncio.sleep", new_callable=AsyncMock) as mock_sleep,
    ):
        result = await client.generate_structured_advice("system", "prompt")

    assert result.summary == sample_gemini_payload.summary
    assert mock_generate.await_count == 3
    assert [call.args[0] for call in mock_sleep.await_args_list] == [1.0, 2.0]
    assert f"HTTP {status_code}" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("status_code", "error_cls"),
    [
        (400, genai_errors.ClientError),
        (500, genai_errors.ServerError),
    ],
)
async def test_gemini_client_never_retries_non_retryable_errors(
    status_code: int,
    error_cls: type[genai_errors.APIError],
    test_settings: Settings,
    caplog: pytest.LogCaptureFixture,
) -> None:
    """Errors other than 503/429 must not be retried and must log the HTTP status code."""
    settings = test_settings.model_copy(
        update={"gemini_api_key": SecretStr("dummy-test-key"), "gemini_fallback_model": None}
    )
    client = GeminiAdviceClient(settings=settings)

    api_error = error_cls(status_code, {"error": {"message": "fail"}})
    mock_generate = AsyncMock(side_effect=api_error)
    client._client = SimpleNamespace(  # type: ignore[assignment]
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=mock_generate))
    )

    with (
        caplog.at_level(logging.WARNING),
        patch("app.clients.gemini.asyncio.sleep", new_callable=AsyncMock) as mock_sleep,
        pytest.raises(GeminiClientError),
    ):
        await client.generate_structured_advice("system", "prompt")

    assert mock_generate.await_count == 1
    mock_sleep.assert_not_awaited()
    assert f"HTTP {status_code}" in caplog.text


@pytest.mark.asyncio
async def test_gemini_client_uses_fallback_model_when_primary_keeps_failing(
    test_settings: Settings,
    sample_gemini_payload: AdvicePayload,
) -> None:
    """When primary model exhausts retries on 503, optional GEMINI_FALLBACK_MODEL is tried."""
    settings = test_settings.model_copy(
        update={
            "gemini_api_key": SecretStr("dummy-test-key"),
            "gemini_model": "gemini-primary",
            "gemini_fallback_model": "gemini-fallback",
        }
    )
    client = GeminiAdviceClient(settings=settings)

    err_503 = genai_errors.ServerError(503, {"error": {"message": "overloaded"}})
    ok_response = SimpleNamespace(text=sample_gemini_payload.model_dump_json())

    called_models: list[str] = []

    async def fake_generate_content(*, model: str, contents: str, config: object) -> object:
        called_models.append(model)
        if model == "gemini-primary":
            raise err_503
        return ok_response

    client._client = SimpleNamespace(  # type: ignore[assignment]
        aio=SimpleNamespace(models=SimpleNamespace(generate_content=fake_generate_content))
    )

    with patch("app.clients.gemini.asyncio.sleep", new_callable=AsyncMock) as mock_sleep:
        result = await client.generate_structured_advice("system", "prompt")

    assert result.summary == sample_gemini_payload.summary
    assert called_models == [
        "gemini-primary",
        "gemini-primary",
        "gemini-primary",
        "gemini-fallback",
    ]
    assert [call.args[0] for call in mock_sleep.await_args_list] == [1.0, 2.0]


@pytest.mark.asyncio
async def test_gemini_client_model_configurable_via_env_var(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """GEMINI_MODEL and GEMINI_FALLBACK_MODEL env vars configure the models used."""
    monkeypatch.setenv("GEMINI_API_KEY", "dummy-env-key")
    monkeypatch.setenv("GEMINI_MODEL", "gemini-custom-primary")
    monkeypatch.setenv("GEMINI_FALLBACK_MODEL", "gemini-custom-fallback")

    env_settings = Settings()
    client = GeminiAdviceClient(settings=env_settings)
    assert client._candidate_models() == [
        "gemini-custom-primary",
        "gemini-custom-fallback",
    ]


# ---------------------------------------------------------------------------
# Provider chain tests (Groq → Gemini → rule-based fallback)
# ---------------------------------------------------------------------------


def _make_mock_llm(name_fragment: str, is_configured: bool = True) -> AsyncMock:
    """Return an AsyncMock that quacks like an LLMClient."""

    class _Fake:
        is_configured = True

        async def generate_structured_advice(
            self, system_instruction: str, prompt: str
        ) -> AdvicePayload:
            raise NotImplementedError

    # Give it a class name containing the fragment so _client_label works
    _Fake.__name__ = f"{name_fragment.capitalize()}AdviceClient"
    mock = AsyncMock(spec=_Fake)
    mock.name = name_fragment
    mock.is_configured = is_configured
    return mock


@pytest.mark.asyncio
async def test_provider_chain_primary_success_no_secondary_called(
    sample_air_quality_response: AirQualityResponse,
    sample_profile: HouseholdProfile,
    sample_gemini_payload: AdvicePayload,
) -> None:
    """When the primary (Groq-like) client succeeds, secondary is never called."""
    mock_aqi = AsyncMock(spec=AQIService)
    mock_aqi.get_air_quality.return_value = sample_air_quality_response

    primary = _make_mock_llm("groq")
    primary.generate_structured_advice.return_value = sample_gemini_payload

    secondary = _make_mock_llm("gemini")
    secondary.generate_structured_advice.return_value = sample_gemini_payload

    service = AdviceService(
        aqi_service=mock_aqi,
        primary_client=primary,
        secondary_client=secondary,
        advice_cache=TTLCache[AdvicePayload](ttl_seconds=1800),
    )

    result = await service.get_advice(
        AdviceRequest(latitude=31.55, longitude=74.35, profile=sample_profile)
    )

    assert result.source == "groq"
    assert result.cached is False
    primary.generate_structured_advice.assert_awaited_once()
    secondary.generate_structured_advice.assert_not_awaited()


@pytest.mark.asyncio
async def test_provider_chain_primary_fails_secondary_succeeds(
    sample_air_quality_response: AirQualityResponse,
    sample_profile: HouseholdProfile,
    sample_gemini_payload: AdvicePayload,
) -> None:
    """When primary raises LLMClientError, secondary is tried and its result is returned."""
    from app.clients.groq import GroqClientError

    mock_aqi = AsyncMock(spec=AQIService)
    mock_aqi.get_air_quality.return_value = sample_air_quality_response

    primary = _make_mock_llm("groq")
    primary.generate_structured_advice.side_effect = GroqClientError("Groq down")

    secondary = _make_mock_llm("gemini")
    secondary.generate_structured_advice.return_value = sample_gemini_payload

    service = AdviceService(
        aqi_service=mock_aqi,
        primary_client=primary,
        secondary_client=secondary,
        advice_cache=TTLCache[AdvicePayload](ttl_seconds=1800),
    )

    result = await service.get_advice(
        AdviceRequest(latitude=31.55, longitude=74.35, profile=sample_profile)
    )

    assert result.source == "gemini"
    assert result.cached is False
    primary.generate_structured_advice.assert_awaited_once()
    secondary.generate_structured_advice.assert_awaited_once()


@pytest.mark.asyncio
async def test_provider_chain_both_fail_uses_rule_based(
    sample_air_quality_response: AirQualityResponse,
    sample_profile: HouseholdProfile,
) -> None:
    """When both primary and secondary raise LLMClientError, deterministic fallback is used."""
    from app.clients.gemini import GeminiClientError
    from app.clients.groq import GroqClientError

    mock_aqi = AsyncMock(spec=AQIService)
    mock_aqi.get_air_quality.return_value = sample_air_quality_response

    primary = _make_mock_llm("groq")
    primary.generate_structured_advice.side_effect = GroqClientError("Groq down")

    secondary = _make_mock_llm("gemini")
    secondary.generate_structured_advice.side_effect = GeminiClientError("Gemini down")

    service = AdviceService(
        aqi_service=mock_aqi,
        primary_client=primary,
        secondary_client=secondary,
        advice_cache=TTLCache[AdvicePayload](ttl_seconds=1800),
    )

    result = await service.get_advice(
        AdviceRequest(latitude=31.55, longitude=74.35, profile=sample_profile)
    )

    assert result.source == "fallback"
    assert result.cached is False
    assert len(result.daily_routine) >= 3
    assert result.disclaimer == MEDICAL_DISCLAIMER


@pytest.mark.asyncio
async def test_provider_chain_no_secondary_falls_back_on_primary_error(
    sample_air_quality_response: AirQualityResponse,
    sample_profile: HouseholdProfile,
) -> None:
    """With no secondary configured, any primary error goes straight to rule-based fallback."""
    from app.clients.groq import GroqClientError

    mock_aqi = AsyncMock(spec=AQIService)
    mock_aqi.get_air_quality.return_value = sample_air_quality_response

    primary = _make_mock_llm("groq")
    primary.generate_structured_advice.side_effect = GroqClientError("Groq down")

    service = AdviceService(
        aqi_service=mock_aqi,
        primary_client=primary,
        secondary_client=None,
        advice_cache=TTLCache[AdvicePayload](ttl_seconds=1800),
    )

    result = await service.get_advice(
        AdviceRequest(latitude=31.55, longitude=74.35, profile=sample_profile)
    )

    assert result.source == "fallback"
