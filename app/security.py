"""Security utilities: prompt sanitization, per-IP rate limiting, and HTTP headers."""

import asyncio
from collections import deque
import ipaddress
import math
import re
import time
from typing import Final

from fastapi import Request
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.config import RATE_LIMIT_MAX_BUCKETS

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f-\x9f\u200b-\u200f\ufeff]")
_INJECTION_PHRASES_RE = re.compile(
    r"(?i)\b("
    r"ignore\s+(all\s+)?(previous|prior|above)\s+(instructions?|prompts?|rules?)|"
    r"disregard\s+(all\s+)?(previous|prior|above)|"
    r"system\s*:|assistant\s*:|developer\s*:|"
    r"you\s+are\s+now|act\s+as|override\s+instructions?|jailbreak"
    r")\b"
)
_SAFE_LOCATION_CHARS_RE = re.compile(r"[^\w\s,.\-/()'\u00C0-\u024F]")
_MULTI_SPACE_RE = re.compile(r"\s+")

SECURITY_HEADERS: Final[tuple[tuple[bytes, bytes], ...]] = (
    (
        b"content-security-policy",
        (
            b"default-src 'self'; "
            b"script-src 'self'; "
            b"style-src 'self'; "
            b"img-src 'self' data:; "
            b"connect-src 'self'; "
            b"font-src 'self'; "
            b"object-src 'none'; "
            b"base-uri 'self'; "
            b"frame-ancestors 'none'; "
            b"form-action 'self'"
        ),
    ),
    (b"x-content-type-options", b"nosniff"),
    (b"x-frame-options", b"DENY"),
    (b"referrer-policy", b"strict-origin-when-cross-origin"),
    (b"permissions-policy", b"geolocation=(self), camera=(), microphone=()"),
    (b"strict-transport-security", b"max-age=63072000; includeSubDomains"),
    (b"cross-origin-opener-policy", b"same-origin"),
    (b"cross-origin-resource-policy", b"same-origin"),
)


def sanitize_prompt_text(
    value: str, max_length: int = 80, fallback: str = "Your area"
) -> str:
    """Sanitize untrusted text before validation or inclusion in an LLM prompt.

    Removes control characters, common prompt-injection directives, markup/code
    fences, and unsafe characters, then normalizes whitespace and truncates.
    """
    cleaned = _CONTROL_CHARS_RE.sub(" ", value)
    cleaned = cleaned.replace("```", " ").replace("<", " ").replace(">", " ")
    cleaned = _INJECTION_PHRASES_RE.sub(" ", cleaned)
    cleaned = _SAFE_LOCATION_CHARS_RE.sub(" ", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip(" ,.-")
    if len(cleaned) > max_length:
        cleaned = cleaned[:max_length].rstrip(" ,.-")
    return cleaned or fallback


def get_client_ip(request: Request, trust_proxy_headers: bool = True) -> str:
    """Extract a validated client IP address from the incoming request."""
    if trust_proxy_headers:
        forwarded_for = request.headers.get("x-forwarded-for", "")
        if forwarded_for:
            candidate = forwarded_for.split(",")[0].strip()
            try:
                return str(ipaddress.ip_address(candidate))
            except ValueError:
                pass
    if request.client and request.client.host:
        return request.client.host
    return "unknown"


class RateLimiter:
    """Async-safe sliding-window in-memory rate limiter keyed by client IP."""

    def __init__(self, max_requests: int, window_seconds: int) -> None:
        """Configure maximum allowed requests per sliding window."""
        self._max_requests = max_requests
        self._window_seconds = window_seconds
        self._buckets: dict[str, deque[float]] = {}
        self._lock = asyncio.Lock()

    async def check(self, client_ip: str) -> tuple[bool, int]:
        """Record a request if under the limit; return (allowed, retry_after_seconds)."""
        now = time.monotonic()
        cutoff = now - self._window_seconds
        async with self._lock:
            if len(self._buckets) >= RATE_LIMIT_MAX_BUCKETS and client_ip not in self._buckets:
                self._prune_stale(cutoff)

            bucket = self._buckets.setdefault(client_ip, deque())
            while bucket and bucket[0] <= cutoff:
                bucket.popleft()

            if len(bucket) >= self._max_requests:
                retry_after = max(1, math.ceil(bucket[0] + self._window_seconds - now))
                return False, retry_after

            bucket.append(now)
            return True, 0

    def _prune_stale(self, cutoff: float) -> None:
        """Remove expired buckets to bound memory usage under high cardinality."""
        stale_keys = [
            key
            for key, timestamps in self._buckets.items()
            if not timestamps or timestamps[-1] <= cutoff
        ]
        for key in stale_keys:
            del self._buckets[key]
        if len(self._buckets) >= RATE_LIMIT_MAX_BUCKETS:
            oldest_key = next(iter(self._buckets))
            del self._buckets[oldest_key]


class SecurityHeadersMiddleware:
    """ASGI middleware that attaches defensive HTTP security headers to all responses."""

    def __init__(self, app: ASGIApp) -> None:
        """Store wrapped ASGI application."""
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        """Inject security headers on HTTP response start events."""
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = list(message.get("headers", []))
                existing = {name.lower() for name, _ in headers}
                for header_name, header_val in SECURITY_HEADERS:
                    if header_name not in existing:
                        headers.append((header_name, header_val))
                message = {**message, "headers": headers}
            await send(message)

        await self.app(scope, receive, send_with_headers)
