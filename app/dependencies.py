"""FastAPI dependency providers for settings, services, and rate limiting."""

from fastapi import HTTPException, Request, status

from app.config import Settings
from app.security import RateLimiter, get_client_ip
from app.services.advice_service import AdviceService
from app.services.aqi_service import AQIService


def get_app_settings(request: Request) -> Settings:
    """Return runtime Settings stored on application state."""
    return request.app.state.settings


def get_aqi_service(request: Request) -> AQIService:
    """Return shared AQIService instance from application state."""
    return request.app.state.aqi_service


def get_advice_service(request: Request) -> AdviceService:
    """Return shared AdviceService instance from application state."""
    return request.app.state.advice_service


async def enforce_rate_limit(request: Request) -> None:
    """Enforce per-IP sliding-window rate limiting for API endpoints."""
    settings: Settings = request.app.state.settings
    limiter: RateLimiter = request.app.state.rate_limiter
    client_ip = get_client_ip(request, trust_proxy_headers=settings.trust_proxy_headers)
    allowed, retry_after = await limiter.check(client_ip)
    if not allowed:
        raise HTTPException(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            detail="Rate limit exceeded. Please wait a moment before trying again.",
            headers={"Retry-After": str(retry_after)},
        )
