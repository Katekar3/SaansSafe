"""FastAPI application factory, lifecycle management, middleware, and static UI."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
import json
import logging
from pathlib import Path
import time
import uuid

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
import httpx

from app.cache import TTLCache
from app.clients.gemini import GeminiAdviceClient
from app.clients.groq import GroqAdviceClient
from app.clients.llm_interface import LLMClient
from app.clients.open_meteo import ExternalServiceError, OpenMeteoClient
from app.config import Settings, get_settings
from app.models.schemas import (
    AirQualityResponse,
    AdvicePayload,
    GeocodeResponse,
    HealthResponse,
)
from app.routes import advice as advice_routes
from app.routes import air_quality as air_quality_routes
from app.security import RateLimiter, SecurityHeadersMiddleware, get_client_ip
from app.services.advice_service import AdviceService
from app.services.aqi_service import AQIService

_STATIC_DIR = Path(__file__).resolve().parent / "static"


class StructuredJsonFormatter(logging.Formatter):
    """Cloud Run-compatible JSON log formatter."""

    def format(self, record: logging.LogRecord) -> str:
        """Format log record as a single-line JSON object."""
        payload: dict[str, object] = {
            "timestamp": datetime.now(UTC).isoformat(),
            "severity": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
        }
        for attr in ("request_id", "method", "path", "status_code", "duration_ms", "client_ip"):
            val = getattr(record, attr, None)
            if val is not None:
                payload[attr] = val
        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


def configure_logging(level_name: str) -> None:
    """Configure root logger with structured JSON output."""
    level = getattr(logging, level_name.upper(), logging.INFO)
    handler = logging.StreamHandler()
    handler.setFormatter(StructuredJsonFormatter())
    root_logger = logging.getLogger()
    root_logger.handlers = [handler]
    root_logger.setLevel(level)


logger = logging.getLogger(__name__)


def create_app(custom_settings: Settings | None = None) -> FastAPI:
    """Create and configure the FastAPI application instance."""
    settings = custom_settings or get_settings()
    configure_logging(settings.log_level)

    @asynccontextmanager
    async def lifespan(application: FastAPI) -> AsyncIterator[None]:
        """Manage shared async HTTP client, API clients, caches, and services."""
        timeout = httpx.Timeout(
            connect=settings.http_connect_timeout_seconds,
            read=settings.http_read_timeout_seconds,
            write=settings.http_read_timeout_seconds,
            pool=settings.http_connect_timeout_seconds,
        )
        limits = httpx.Limits(max_connections=50, max_keepalive_connections=20)
        http_client = httpx.AsyncClient(
            timeout=timeout,
            limits=limits,
            headers={"User-Agent": f"{settings.app_name}/{settings.app_version}"},
        )

        open_meteo_client = OpenMeteoClient(http_client=http_client, settings=settings)
        gemini_client = GeminiAdviceClient(settings=settings)
        groq_client = GroqAdviceClient(settings=settings)

        # Assign primary/secondary providers based on LLM_PROVIDER setting
        if settings.llm_provider == "groq":
            primary_llm: LLMClient = groq_client
            secondary_llm: LLMClient | None = gemini_client if gemini_client.is_configured else None
        else:
            primary_llm = gemini_client
            secondary_llm = groq_client if groq_client.is_configured else None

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
            client=open_meteo_client,
            geocode_cache=geocode_cache,
            aqi_cache=aqi_cache,
        )
        advice_service = AdviceService(
            aqi_service=aqi_service,
            primary_client=primary_llm,
            secondary_client=secondary_llm,
            advice_cache=advice_cache,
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
            "Application started (env=%s, llm_provider=%s, gemini_configured=%s, groq_configured=%s)",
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

    @application.middleware("http")
    async def request_logging_middleware(request: Request, call_next):
        """Attach a request ID and emit structured access logs."""
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:12]
        start = time.perf_counter()
        response = await call_next(request)
        duration_ms = round((time.perf_counter() - start) * 1000, 2)
        response.headers["X-Request-ID"] = request_id
        logger.info(
            "HTTP request completed",
            extra={
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status_code": response.status_code,
                "duration_ms": duration_ms,
                "client_ip": get_client_ip(request, settings.trust_proxy_headers),
            },
        )
        return response

    @application.exception_handler(ExternalServiceError)
    async def external_service_exception_handler(
        request: Request, exc: ExternalServiceError
    ) -> JSONResponse:
        """Return a safe, generic error message when upstream APIs fail."""
        logger.error("External service error on %s: %s", request.url.path, exc)
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={
                "detail": "Live air quality data is temporarily unavailable. Please try again shortly."
            },
        )

    @application.exception_handler(RequestValidationError)
    async def validation_exception_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """Return concise validation errors without internal stack details."""
        logger.info("Request validation failed on %s: %s", request.url.path, exc.errors())
        return JSONResponse(
            status_code=422,
            content={"detail": "Invalid request parameters. Please check your inputs."},
        )

    @application.exception_handler(Exception)
    async def unhandled_exception_handler(
        request: Request, exc: Exception
    ) -> JSONResponse:
        """Catch-all handler preventing raw tracebacks from reaching clients."""
        logger.exception("Unhandled error on %s", request.url.path, exc_info=exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={
                "detail": "An unexpected error occurred. Please try again later."
            },
        )

    application.include_router(air_quality_routes.router)
    application.include_router(advice_routes.router)

    if _STATIC_DIR.is_dir():
        application.mount(
            "/static", StaticFiles(directory=str(_STATIC_DIR)), name="static"
        )

    @application.get("/", include_in_schema=False)
    async def serve_index() -> FileResponse:
        """Serve the single-page frontend."""
        return FileResponse(_STATIC_DIR / "index.html")

    @application.get("/health", response_model=HealthResponse, tags=["system"])
    async def health_check(request: Request) -> HealthResponse:
        """Cloud Run readiness and liveness probe endpoint."""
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
