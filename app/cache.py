"""Bounded in-memory TTL cache for API responses and AI advice."""

import asyncio
from collections import OrderedDict
import time
from typing import Generic, TypeVar

T = TypeVar("T")


class TTLCache(Generic[T]):
    """Async-safe bounded LRU+TTL in-memory cache."""

    def __init__(self, ttl_seconds: int, max_entries: int = 512) -> None:
        """Initialize the cache with TTL and maximum entry count."""
        self._ttl_seconds = ttl_seconds
        self._max_entries = max_entries
        self._store: OrderedDict[str, tuple[float, T]] = OrderedDict()
        self._lock = asyncio.Lock()

    async def get(self, key: str) -> T | None:
        """Fetch an unexpired value by key, returning None on miss or expiry."""
        if self._ttl_seconds <= 0:
            return None
        now = time.monotonic()
        async with self._lock:
            entry = self._store.get(key)
            if entry is None:
                return None
            expires_at, value = entry
            if now >= expires_at:
                del self._store[key]
                return None
            self._store.move_to_end(key)
            return value

    async def set(self, key: str, value: T) -> None:
        """Store a value under key with TTL expiration and LRU eviction."""
        if self._ttl_seconds <= 0:
            return
        expires_at = time.monotonic() + self._ttl_seconds
        async with self._lock:
            if key in self._store:
                self._store.move_to_end(key)
            self._store[key] = (expires_at, value)
            while len(self._store) > self._max_entries:
                self._store.popitem(last=False)

    async def clear(self) -> None:
        """Clear all entries from the cache."""
        async with self._lock:
            self._store.clear()
