"""Async Gemini client using the official google-genai SDK with strict JSON output."""

import asyncio
import logging
from typing import Final

from google import genai
from google.genai import errors as genai_errors
from google.genai import types
from pydantic import ValidationError

from app.config import Settings
from app.models.schemas import AdvicePayload
from app.clients.llm_interface import LLMClientError, LLMTimeoutError

logger = logging.getLogger(__name__)

GEMINI_MAX_RETRIES: Final[int] = 2
GEMINI_RETRY_BACKOFF_BASE_SECONDS: Final[float] = 1.0
RETRYABLE_GEMINI_STATUS_CODES: Final[frozenset[int]] = frozenset({429, 503})


class GeminiClientError(LLMClientError):
    """Raised when Gemini advice generation fails or returns invalid output."""


class GeminiTimeoutError(GeminiClientError, LLMTimeoutError):
    """Raised when Gemini does not respond within the configured timeout."""


def _extract_http_status_code(exc: Exception) -> int | None:
    """Extract an HTTP status code from a Gemini SDK or HTTP error if available."""
    if isinstance(exc, genai_errors.APIError):
        return exc.code if isinstance(exc.code, int) else None

    for attr in ("code", "status_code"):
        value = getattr(exc, attr, None)
        if isinstance(value, int) and 100 <= value <= 599:
            return value

    response = getattr(exc, "response", None)
    status_code = getattr(response, "status_code", None)
    if isinstance(status_code, int) and 100 <= status_code <= 599:
        return status_code

    return None


class GeminiAdviceClient:
    """Wrapper around google.genai.Client for structured JSON advice generation."""

    name: Final[str] = "gemini"

    def __init__(self, settings: Settings) -> None:
        """Initialize the Gemini SDK client if GEMINI_API_KEY is configured."""
        self._settings = settings
        api_key = (
            settings.gemini_api_key.get_secret_value().strip()
            if settings.gemini_api_key is not None
            else ""
        )
        self._client: genai.Client | None = (
            genai.Client(api_key=api_key) if api_key else None
        )

    @property
    def is_configured(self) -> bool:
        """Return True if a non-empty Gemini API key is configured."""
        return self._client is not None

    def _candidate_models(self) -> list[str]:
        """Return ordered primary and optional distinct fallback model names."""
        models = [self._settings.gemini_model]
        fallback = self._settings.gemini_fallback_model
        if fallback and fallback != self._settings.gemini_model:
            models.append(fallback)
        return models

    async def generate_structured_advice(
        self, system_instruction: str, prompt: str
    ) -> AdvicePayload:
        """Request structured JSON advice from Gemini with retries and fallback model."""
        if self._client is None:
            raise GeminiClientError("Gemini API key is not configured")
        client = self._client

        config = types.GenerateContentConfig(
            system_instruction=system_instruction,
            response_mime_type="application/json",
            response_json_schema=AdvicePayload.model_json_schema(),
            temperature=self._settings.gemini_temperature,
            max_output_tokens=self._settings.gemini_max_output_tokens,
        )

        last_error = GeminiClientError("No Gemini model configured")
        candidate_models = self._candidate_models()

        for index, model_name in enumerate(candidate_models):
            try:
                return await self._generate_with_retries(client, model_name, prompt, config)
            except GeminiClientError as exc:
                last_error = exc
                if index < len(candidate_models) - 1:
                    logger.warning(
                        "Primary Gemini model '%s' failed; trying fallback model '%s'",
                        model_name,
                        candidate_models[index + 1],
                    )

        raise last_error

    async def _generate_with_retries(
        self,
        client: genai.Client,
        model_name: str,
        prompt: str,
        config: types.GenerateContentConfig,
    ) -> AdvicePayload:
        """Call generate_content for one model, retrying only 429 and 503 errors."""
        max_attempts = GEMINI_MAX_RETRIES + 1

        for attempt in range(max_attempts):
            try:
                response = await asyncio.wait_for(
                    client.aio.models.generate_content(
                        model=model_name,
                        contents=prompt,
                        config=config,
                    ),
                    timeout=self._settings.gemini_timeout_seconds,
                )
            except TimeoutError as exc:
                logger.warning(
                    "Gemini request timed out after %.1fs on model=%s",
                    self._settings.gemini_timeout_seconds,
                    model_name,
                )
                raise GeminiTimeoutError("Gemini request timed out") from exc
            except Exception as exc:  # noqa: BLE001
                status_code = _extract_http_status_code(exc)
                error_name = type(exc).__name__
                is_retryable = status_code in RETRYABLE_GEMINI_STATUS_CODES

                if is_retryable and attempt < GEMINI_MAX_RETRIES:
                    delay = GEMINI_RETRY_BACKOFF_BASE_SECONDS * (2**attempt)
                    logger.warning(
                        "Gemini API call failed with HTTP %s (%s) on model=%s; "
                        "retrying in %.1fs (retry %d/%d)",
                        status_code,
                        error_name,
                        model_name,
                        delay,
                        attempt + 1,
                        GEMINI_MAX_RETRIES,
                        extra={"status_code": status_code},
                    )
                    await asyncio.sleep(delay)
                    continue

                status_label = str(status_code) if status_code is not None else "unknown"
                logger.warning(
                    "Gemini API call failed with HTTP %s (%s) on model=%s",
                    status_label,
                    error_name,
                    model_name,
                    extra={"status_code": status_code},
                )
                raise GeminiClientError(
                    f"Gemini API call failed (HTTP {status_label})"
                ) from exc

            raw_text = getattr(response, "text", None)
            if not raw_text or not isinstance(raw_text, str):
                logger.warning(
                    "Gemini returned empty text response on model=%s", model_name
                )
                raise GeminiClientError("Gemini returned empty response")

            try:
                return AdvicePayload.model_validate_json(raw_text)
            except ValidationError as exc:
                logger.warning(
                    "Gemini response failed Pydantic validation on model=%s: %s",
                    model_name,
                    exc,
                )
                raise GeminiClientError("Gemini response failed schema validation") from exc

        raise GeminiClientError("Gemini API call failed after retries")

    async def close(self) -> None:
        """Release underlying async SDK resources if initialized."""
        if self._client is not None:
            aio_client = getattr(self._client, "aio", None)
            aclose = getattr(aio_client, "aclose", None)
            if callable(aclose):
                await aclose()
