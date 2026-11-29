"""Exception handlers that return safe, generic error responses."""

import logging

from fastapi import FastAPI, Request, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from app.clients.open_meteo import ExternalServiceError

logger = logging.getLogger(__name__)

HTTP_UNPROCESSABLE = 422


def register_exception_handlers(application: FastAPI) -> None:
    """Attach handlers that never leak internal details or stack traces to clients."""

    @application.exception_handler(ExternalServiceError)
    async def external_service_error_handler(
        request: Request, exc: ExternalServiceError
    ) -> JSONResponse:
        """Return a generic message when an upstream API fails."""
        logger.error("External service error on %s: %s", request.url.path, exc)
        return JSONResponse(
            status_code=status.HTTP_502_BAD_GATEWAY,
            content={
                "detail": (
                    "Live air quality data is temporarily unavailable. "
                    "Please try again shortly."
                )
            },
        )

    @application.exception_handler(RequestValidationError)
    async def validation_error_handler(
        request: Request, exc: RequestValidationError
    ) -> JSONResponse:
        """Return a concise validation error without internal details."""
        logger.info("Request validation failed on %s: %s", request.url.path, exc.errors())
        return JSONResponse(
            status_code=HTTP_UNPROCESSABLE,
            content={"detail": "Invalid request parameters. Please check your inputs."},
        )

    @application.exception_handler(Exception)
    async def unhandled_error_handler(request: Request, exc: Exception) -> JSONResponse:
        """Catch-all handler that keeps raw tracebacks away from clients."""
        logger.exception("Unhandled error on %s", request.url.path, exc_info=exc)
        return JSONResponse(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            content={"detail": "An unexpected error occurred. Please try again later."},
        )
