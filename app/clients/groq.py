"""Async Groq client (OpenAI-compatible chat completions API) with strict JSON output."""

import asyncio
import json
import logging
from typing import Final

import httpx
from pydantic import ValidationError

from app.clients.llm_interface import LLMClientError, LLMTimeoutError
from app.config import Settings
from app.models.schemas import AdvicePayload

logger = logging.getLogger(__name__)

GROQ_CHAT_COMPLETIONS_URL: Final[str] = (
    "https://api.groq.com/openai/v1/chat/completions"
)
GROQ_MAX_RETRIES: Final[int] = 2
GROQ_RETRY_BACKOFF_BASE_SECONDS: Final[float] = 1.0
RETRYABLE_GROQ_STATUS_CODES: Final[frozenset[int]] = frozenset({429, 503})
GROQ_TEMPERATURE: Final[float] = 0.3
GROQ_MAX_TOKENS: Final[int] = 4096
GROQ_REASONING_EFFORT: Final[str] = "low"
GROQ_ERROR_DETAIL_MAX_CHARS: Final[int] = 300

_JSON_RULES: Final[str] = (
    "Respond with exactly ONE JSON object and nothing else (no markdown, no prose). "
    "It must validate against this JSON Schema. Respect every maxLength and every "
    "minItems/maxItems limit:\n"
)


class GroqClientError(LLMClientError):
    """Raised when Groq advice generation fails or returns invalid output."""


class GroqTimeoutError(GroqClientError, LLMTimeoutError):
    """Raised when Groq does not respond within the configured timeout."""


class GroqAdviceClient:
    """Wrapper around the Groq chat completions API for structured JSON advice."""

    name: Final[str] = "groq"

    def __init__(
        self, settings: Settings, http_client: httpx.AsyncClient | None = None
    ) -> None:
        """Initialize the client if GROQ_API_KEY is configured.

        Args:
            settings: Application settings holding the Groq key, model and timeout.
            http_client: Optional pre-built client (used by tests to inject a mock transport).
        """
        self._settings = settings
        self._api_key = (
            settings.groq_api_key.get_secret_value().strip()
            if settings.groq_api_key is not None
            else ""
        )
        self._client: httpx.AsyncClient | None = None
        if self._api_key:
            self._client = http_client or httpx.AsyncClient(
                timeout=settings.groq_timeout_seconds
            )

    @property
    def is_configured(self) -> bool:
        """Return True if a non-empty Groq API key is configured."""
        return self._client is not None

    async def generate_structured_advice(
        self, system_instruction: str, prompt: str
    ) -> AdvicePayload:
        """Request structured JSON advice from Groq, retrying only 429 and 503."""
        if self._client is None:
            raise GroqClientError("Groq API key is not configured")
        client = self._client

        schema = json.dumps(
            AdvicePayload.model_json_schema(), separators=(",", ":")
        )
        body = {
            "model": self._settings.groq_model,
            "messages": [
                {
                    "role": "system",
                    "content": f"{system_instruction}\n\n{_JSON_RULES}{schema}",
                },
                {"role": "user", "content": prompt},
            ],
            "response_format": {"type": "json_object"},
            "temperature": GROQ_TEMPERATURE,
            "max_tokens": GROQ_MAX_TOKENS,
        }
        if "gpt-oss" in self._settings.groq_model:
            body["reasoning_effort"] = GROQ_REASONING_EFFORT
        headers = {"Authorization": f"Bearer {self._api_key}"}

        for attempt in range(GROQ_MAX_RETRIES + 1):
            response = await self._post(client, body, headers)
            status = response.status_code

            if status in RETRYABLE_GROQ_STATUS_CODES and attempt < GROQ_MAX_RETRIES:
                delay = GROQ_RETRY_BACKOFF_BASE_SECONDS * (2**attempt)
                logger.warning(
                    "Groq returned HTTP %s on model=%s; retrying in %.1fs (retry %d/%d)",
                    status,
                    self._settings.groq_model,
                    delay,
                    attempt + 1,
                    GROQ_MAX_RETRIES,
                )
                await asyncio.sleep(delay)
                continue

            if status >= 400:
                logger.warning(
                    "Groq API call failed with HTTP %s on model=%s: %s",
                    status,
                    self._settings.groq_model,
                    response.text[:GROQ_ERROR_DETAIL_MAX_CHARS],
                )
                raise GroqClientError(f"Groq API call failed (HTTP {status})")

            return self._parse_payload(response)

        raise GroqClientError("Groq API call failed after retries")

    async def _post(
        self,
        client: httpx.AsyncClient,
        body: dict[str, object],
        headers: dict[str, str],
    ) -> httpx.Response:
        """POST to Groq, translating transport errors into client errors."""
        try:
            return await client.post(
                GROQ_CHAT_COMPLETIONS_URL, json=body, headers=headers
            )
        except httpx.TimeoutException as exc:
            logger.warning(
                "Groq request timed out after %.1fs",
                self._settings.groq_timeout_seconds,
            )
            raise GroqTimeoutError("Groq request timed out") from exc
        except httpx.HTTPError as exc:
            logger.warning("Groq transport error: %s", type(exc).__name__)
            raise GroqClientError("Groq API call failed (network error)") from exc

    @staticmethod
    def _parse_payload(response: httpx.Response) -> AdvicePayload:
        """Extract and validate the JSON advice payload from a chat completion."""
        try:
            content = response.json()["choices"][0]["message"]["content"]
        except (ValueError, KeyError, IndexError, TypeError) as exc:
            raise GroqClientError("Groq returned an unexpected response shape") from exc

        if not content or not isinstance(content, str):
            raise GroqClientError("Groq returned empty response")

        try:
            return AdvicePayload.model_validate_json(content)
        except ValidationError as exc:
            logger.warning("Groq response failed schema validation: %s", exc)
            raise GroqClientError("Groq response failed schema validation") from exc

    async def close(self) -> None:
        """Release the underlying HTTP client."""
        if self._client is not None:
            await self._client.aclose()