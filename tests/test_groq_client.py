"""Tests for GroqAdviceClient using a mocked HTTP transport (no real network calls)."""

import json

import httpx
import pytest

from app.clients import groq as groq_module
from app.clients.groq import GroqAdviceClient, GroqClientError, GroqTimeoutError
from app.config import Settings

_TIP = {"action": "Close windows", "reason": "Smog peaks", "impact": "Estimated 20-40% lower"}
VALID_PAYLOAD = {
    "summary": "Air is moderate today.",
    "daily_routine": [
        {
            "time_window": "15:00-17:00",
            "activity_type": "outdoor_activity",
            "action": "Walk outside",
            "reason": "Lowest AQI window",
            "impact": "Estimated 10-25% lower exposure",
        }
    ]
    * 3,
    "indoor_hacks": [_TIP] * 3,
    "sustainable_alternatives": [{**_TIP, "focus_area": "commute"}] * 3,
}


def _completion(content: str) -> dict:
    return {"choices": [{"message": {"content": content}}]}


def _make_client(test_settings: Settings, handler) -> GroqAdviceClient:
    settings = Settings.model_validate(
        {**test_settings.model_dump(), "groq_api_key": "dummy-test-key"}
    )
    http_client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return GroqAdviceClient(settings, http_client=http_client)


@pytest.fixture(autouse=True)
def _no_sleep(monkeypatch: pytest.MonkeyPatch) -> None:
    async def instant(_delay: float) -> None:
        return None

    monkeypatch.setattr(groq_module.asyncio, "sleep", instant)


async def test_success_returns_validated_payload(test_settings: Settings) -> None:
    client = _make_client(
        test_settings,
        lambda request: httpx.Response(200, json=_completion(json.dumps(VALID_PAYLOAD))),
    )
    payload = await client.generate_structured_advice("system", "prompt")
    assert payload.summary == "Air is moderate today."
    assert len(payload.daily_routine) == 3


async def test_not_configured_raises(test_settings: Settings) -> None:
    settings = Settings.model_validate({**test_settings.model_dump(), "groq_api_key": None})
    client = GroqAdviceClient(settings)
    assert client.is_configured is False
    with pytest.raises(GroqClientError):
        await client.generate_structured_advice("system", "prompt")


async def test_bad_json_raises(test_settings: Settings) -> None:
    client = _make_client(
        test_settings,
        lambda request: httpx.Response(200, json=_completion("not json at all")),
    )
    with pytest.raises(GroqClientError):
        await client.generate_structured_advice("system", "prompt")


async def test_rate_limit_then_success_retries(test_settings: Settings) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        if calls["n"] == 1:
            return httpx.Response(429)
        return httpx.Response(200, json=_completion(json.dumps(VALID_PAYLOAD)))

    client = _make_client(test_settings, handler)
    payload = await client.generate_structured_advice("system", "prompt")
    assert calls["n"] == 2
    assert payload.summary


async def test_rate_limit_exhausts_retries(test_settings: Settings) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(429)

    client = _make_client(test_settings, handler)
    with pytest.raises(GroqClientError):
        await client.generate_structured_advice("system", "prompt")
    assert calls["n"] == groq_module.GROQ_MAX_RETRIES + 1


async def test_auth_error_is_not_retried(test_settings: Settings) -> None:
    calls = {"n": 0}

    def handler(request: httpx.Request) -> httpx.Response:
        calls["n"] += 1
        return httpx.Response(401)

    client = _make_client(test_settings, handler)
    with pytest.raises(GroqClientError):
        await client.generate_structured_advice("system", "prompt")
    assert calls["n"] == 1


async def test_timeout_raises_timeout_error(test_settings: Settings) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("slow", request=request)

    client = _make_client(test_settings, handler)
    with pytest.raises(GroqTimeoutError):
        await client.generate_structured_advice("system", "prompt")