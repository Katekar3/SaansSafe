"""Tests for the /health endpoint and the generic error handlers."""

from collections.abc import AsyncIterator

import httpx
import pytest_asyncio

from app.config import Settings
from app.main import create_app


@pytest_asyncio.fixture
async def gemini_client(test_settings: Settings) -> AsyncIterator[httpx.AsyncClient]:
    """App configured with Gemini as the primary provider (no keys set)."""
    settings = test_settings.model_copy(update={"llm_provider": "gemini"})
    app = create_app(custom_settings=settings)

    @app.get("/boom")
    async def boom() -> None:
        raise RuntimeError("secret internal detail")

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
        async with httpx.AsyncClient(
            transport=transport, base_url="http://testserver"
        ) as client:
            yield client


async def test_health_reports_active_provider(gemini_client: httpx.AsyncClient) -> None:
    """/health exposes the configured provider and whether it has a key."""
    response = await gemini_client.get("/health")
    body = response.json()
    assert response.status_code == 200
    assert body["status"] == "ok"
    assert body["llm_provider"] == "gemini"
    assert body["llm_configured"] is False


async def test_unhandled_error_returns_generic_message(
    gemini_client: httpx.AsyncClient,
) -> None:
    """Unexpected errors must not leak internal details to the client."""
    response = await gemini_client.get("/boom")
    assert response.status_code == 500
    assert "secret internal detail" not in response.text
    assert "Traceback" not in response.text


async def test_validation_error_is_generic(gemini_client: httpx.AsyncClient) -> None:
    """Validation failures return the shared generic 422 message."""
    response = await gemini_client.get("/api/v1/geocode", params={"q": "a"})
    assert response.status_code == 422
    assert response.json()["detail"] == "Invalid request parameters. Please check your inputs."
