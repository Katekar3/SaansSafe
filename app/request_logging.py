"""Request-ID and structured access-log middleware."""

from collections.abc import Awaitable, Callable
import logging
import time
import uuid

from fastapi import FastAPI, Request, Response

from app.config import Settings
from app.security import get_client_ip

logger = logging.getLogger(__name__)

REQUEST_ID_LENGTH = 12


def register_request_logging(application: FastAPI, settings: Settings) -> None:
    """Attach middleware that tags each request with an ID and logs its outcome."""

    @application.middleware("http")
    async def request_logging_middleware(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """Attach a request ID and emit a structured access log."""
        request_id = request.headers.get("x-request-id") or uuid.uuid4().hex[:REQUEST_ID_LENGTH]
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
