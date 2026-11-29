"""FastAPI application factory, lifecycle management and static UI."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
import logging
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
import httpx

from app.cache import TTLCache
from app.clients.gemini import GeminiAdviceClient
from app.clients.groq import GroqAdviceClient
from app.clients.llm_interface import LLMClient
from app.clients.open_meteo import OpenMeteoClient
from app.config import Settings, get_settings
from app.error_handlers import register_exception_handlers
from app.logging_config import configure_logging
from app.models.schemas import (
    AdvicePayload,
    AirQualityResponse,
    GeocodeResponse,
    HealthResponse,
)
from app.request_logging import register_request_logging
from app.routes import advice as advice_routes
from app.routes import air_quality as air_quality_routes
from app.security import RateLimiter, SecurityHeadersMiddleware
from app.services.advice_service import AdviceService
from app.services.aqi_service import AQIService

_STATIC_DIR = Path(__file__).resolve().parent / "static"
HTTP_MAX_CONNECTIONS = 50
HTTP_MAX_KEEPALIVE_CONNECTIONS = 20

logger = logging.getLogger(__name__)


def _build_http_client(settings: Settings) -> httpx.AsyncClient:
    """Create the shared outbound HTTP client with timeouts and connection limits."""
    timeout = httpx.Timeout(
        connect=settings.http_connect_timeout_seconds,
        read=settings.http_read_timeout_seconds,
        write=settings.http_read_timeout_seconds,
        pool=settings.http_connect_timeout_seconds,
    )
    limits = httpx.Limits(
        max_connections=HTTP_MAX_CONNECTIONS,
        max_keepalive_connections=HTTP_MAX_KEEPALIVE_CONNECTIONS,
    )
    return httpx.AsyncClient(
        timeout=timeout,
        limits=limits,
        headers={"User-Agent": f"{settings.app_name}/{settings.app_version}"},
    )


def _select_providers(
    settings: Settings,
    gemini_client: GeminiAdviceClient,
    groq_client: GroqAdviceClient,
) -> tuple[LLMClient, LLMClient | None]:
    """Pick the primary provider from LLM_PROVIDER; the other is an optional backup."""
    if settings.llm_provider == "groq":
        primary: LLMClient = groq_client
        backup: LLMClient = gemini_client
    else:
        primary = gemini_client
        backup = groq_client
    return primary, (backup if backup.is_configured else None)


def _build_services(
    settings: Settings,
    http_client: httpx.AsyncClient,
    primary_llm: LLMClient,
    secondary_llm: LLMClient | None,
) -> tuple[AQIService, AdviceService]:
    """Create the caches and wire up the AQI and advice services."""
    geocode_cache: TTLCache[GeocodeResponse] = TTLCache(
        ttl_seconds=settings.geocode_cache_ttl_seconds,
        max_entries=settings.cache_max_entries,
    )
    aqi_cache: TTLCache[AirQualityResponse] = TTLCache(
        ttl_seconds=settings.aqi_cache_ttl_seconds,
        max_entries=settings.cache_max_entries,
    )
    advice_cache: TTLCache[tuple[AdvicePayload, str]] = TTLCache(
        ttl_seconds=settings.advice_cache_ttl_seconds,
        max_entries=settings.cache_max_entries,
    )
    aqi_service = AQIService(
        client=OpenMeteoClient(http_client=http_client, settings=settings),
        geocode_cache=geocode_cache,
        aqi_cache=aqi_cache,
    )
    advice_service = AdviceService(
        aqi_service=aqi_service,
        primary_client=primary_llm,
        secondary_client=secondary_llm,
        advice_cache=advice_cache,
    )
    return aqi_service, advice_service


def create_app(custom_settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = custom_settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        """Create shared clients and services on startup and release them on shutdown."""
        http_client = _build_http_client(settings)
        gemini_client = GeminiAdviceClient(settings=settings)
        groq_client = GroqAdviceClient(settings=settings)
        primary_llm, secondary_llm = _select_providers(settings, gemini_client, groq_client)
        aqi_service, advice_service = _build_services(
            settings, http_client, primary_llm, secondary_llm
        )

        application.state.settings = settings
        application.state.http_client = http_client
        application.state.gemini_client = gemini_client
        application.state.groq_client = groq_client
        application.state.primary_llm = primary_llm
        application.state.rate_limiter = RateLimiter(
            max_requests=settings.rate_limit_requests,
            window_seconds=settings.rate_limit_window_seconds,
        )
        application.state.aqi_service = aqi_service
        application.state.advice_service = advice_service

        logger.info(
            "Application started (env=%s, llm_provider=%s, "
            "gemini_configured=%s, groq_configured=%s)",
            settings.environment,
            settings.llm_provider,
            gemini_client.is_configured,
            groq_client.is_configured,
        )
        try:
            yield
        finally:
            await gemini_client.close()
            await groq_client.close()
            await http_client.aclose()
            logger.info("Application shut down cleanly")

    application = FastAPI(
        title=settings.app_name,
        version=settings.app_version,
        docs_url="/docs" if settings.environment == "development" else None,
        redoc_url=None,
        lifespan=lifespan,
    )

    application.add_middleware(SecurityHeadersMiddleware)
    application.add_middleware(
        CORSMiddleware,
        allow_origins=settings.allowed_origins,
        allow_credentials=False,
        allow_methods=["GET", "POST"],
        allow_headers=["Content-Type"],
    )
    register_request_logging(application, settings)
    register_exception_handlers(application)

    application.include_router(air_quality_routes.router)
    application.include_router(advice_routes.router)

    if _STATIC_DIR.is_dir():
        application.mount("/static", StaticFiles(directory=str(_STATIC_DIR)), name="static")

    @application.get("/", include_in_schema=False)
    async def serve_index() -> FileResponse:
        """Serve the single-page frontend."""
        return FileResponse(_STATIC_DIR / "index.html")

    @application.get("/health", response_model=HealthResponse, tags=["system"])
    async def health_check(request: Request) -> HealthResponse:
        """Readiness and liveness probe endpoint."""
        gemini_client: GeminiAdviceClient = request.app.state.gemini_client
        primary_llm: LLMClient = request.app.state.primary_llm
        return HealthResponse(
            status="ok",
            app=settings.app_name,
            version=settings.app_version,
            gemini_configured=gemini_client.is_configured,
            llm_provider=settings.llm_provider,
            llm_configured=primary_llm.is_configured,
            timestamp=datetime.now(UTC).isoformat(),
        )

    return application


app = create_app()
