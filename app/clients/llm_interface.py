"""Protocol (interface) for LLM advice clients used by AdviceService."""

from typing import Protocol, runtime_checkable

from app.models.schemas import GeminiAdvicePayload


class LLMClientError(Exception):
    """Base error raised when any LLM advice client fails or returns invalid output."""


class LLMTimeoutError(LLMClientError):
    """Raised when an LLM client does not respond within the configured timeout."""


@runtime_checkable
class LLMClient(Protocol):
    """Structural interface that all LLM advice clients must satisfy."""

    @property
    def is_configured(self) -> bool:
        """Return True if the client has a valid API key and is ready to call."""
        ...

    async def generate_structured_advice(
        self, system_instruction: str, prompt: str
    ) -> GeminiAdvicePayload:
        """Generate structured advice JSON validated against GeminiAdvicePayload.

        Args:
            system_instruction: Provider-level system prompt.
            prompt: User-turn content with AQI data and household profile.

        Returns:
            A validated GeminiAdvicePayload instance.

        Raises:
            LLMClientError: On API error, bad JSON, or schema validation failure.
            LLMTimeoutError: When the request times out.
        """
        ...

    async def close(self) -> None:
        """Release any underlying async HTTP or SDK resources."""
        ...
