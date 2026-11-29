"""Advice orchestration: AQI lookup, caching, the LLM provider chain, and rule-based fallback."""

import hashlib
import json
import logging
from typing import Final

from app.cache import TTLCache
from app.clients.llm_interface import LLMClient, LLMClientError
from app.config import MEDICAL_DISCLAIMER
from app.models.schemas import (
    AQICategory,
    AdvicePayload,
    AdviceRequest,
    AdviceResponse,
    AirQualityResponse,
    HouseholdProfile,
)
from app.services.advice_prompt import SYSTEM_INSTRUCTION, build_advice_prompt
from app.services.aqi_service import AQIService
from app.services.fallback_advice import build_fallback_advice

logger = logging.getLogger(__name__)

FALLBACK_SOURCE: Final[str] = "fallback"


def build_advice_cache_key(category: AQICategory, profile: HouseholdProfile) -> str:
    """Create a deterministic SHA-256 cache key from AQI category and household profile."""
    canonical = json.dumps(
        {
            "aqi_category": category.value,
            "profile": profile.model_dump(mode="json"),
        },
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(canonical.encode("utf-8")).hexdigest()


def _build_response(
    payload: AdvicePayload,
    air_quality: AirQualityResponse,
    source: str,
    cached: bool,
) -> AdviceResponse:
    """Wrap an advice payload with AQI context, source label and the medical disclaimer."""
    return AdviceResponse(
        **payload.model_dump(),
        aqi_category=air_quality.category,
        us_aqi=air_quality.us_aqi,
        source=source,
        cached=cached,
        disclaimer=MEDICAL_DISCLAIMER,
    )


class AdviceService:
    """Coordinates AQI fetching, advice caching, LLM structured generation, and fallback."""

    def __init__(
        self,
        aqi_service: AQIService,
        primary_client: LLMClient,
        advice_cache: TTLCache[tuple[AdvicePayload, str]],
        secondary_client: LLMClient | None = None,
    ) -> None:
        """Initialize the service.

        Args:
            aqi_service: Fetches live AQI data.
            primary_client: First LLM provider to try.
            advice_cache: TTL cache of (payload, provider name) keyed by a hash of
                AQI category and household profile.
            secondary_client: Optional backup LLM provider if the primary fails.
        """
        self._aqi_service = aqi_service
        self._primary_client = primary_client
        self._secondary_client = secondary_client
        self._advice_cache = advice_cache

    @property
    def _clients(self) -> list[LLMClient]:
        """Return the configured provider chain in priority order."""
        clients = [self._primary_client]
        if self._secondary_client is not None:
            clients.append(self._secondary_client)
        return clients

    async def get_advice(self, request: AdviceRequest) -> AdviceResponse:
        """Return advice from cache, the LLM provider chain, or the rule-based fallback."""
        air_quality = await self._aqi_service.get_air_quality(
            request.latitude, request.longitude
        )
        cache_key = build_advice_cache_key(air_quality.category, request.profile)

        cached_entry = await self._advice_cache.get(cache_key)
        if cached_entry is not None:
            payload, source = cached_entry
            return _build_response(payload, air_quality, source, cached=True)

        prompt = build_advice_prompt(air_quality, request.location_name, request.profile)
        generated = await self._generate_from_providers(prompt)
        if generated is not None:
            await self._advice_cache.set(cache_key, generated)
            payload, source = generated
            return _build_response(payload, air_quality, source, cached=False)

        fallback_payload = build_fallback_advice(air_quality, request.profile)
        return _build_response(
            fallback_payload, air_quality, FALLBACK_SOURCE, cached=False
        )

    async def _generate_from_providers(
        self, prompt: str
    ) -> tuple[AdvicePayload, str] | None:
        """Try each configured provider in order; return (payload, provider name) or None."""
        for client in self._clients:
            if not client.is_configured:
                continue
            try:
                payload = await client.generate_structured_advice(
                    SYSTEM_INSTRUCTION, prompt
                )
            except LLMClientError as exc:
                logger.warning(
                    "LLM provider '%s' failed; trying next provider or fallback: %s",
                    client.name,
                    exc,
                )
                continue
            return payload, client.name
        return None
