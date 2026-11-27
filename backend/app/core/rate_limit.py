"""Fixed-window rate limiter. Redis-backed when REDIS_URL is set (shared across
replicas), in-memory otherwise (single-process dev/test)."""
from __future__ import annotations

import asyncio
import time

from fastapi import Request

from app.core.config import settings
from app.core.errors import RateLimited


class _MemoryBackend:
    def __init__(self) -> None:
        self._hits: dict[str, tuple[int, float]] = {}
        self._lock = asyncio.Lock()

    async def hit(self, key: str, window: int) -> int:
        now = time.monotonic()
        async with self._lock:
            count, reset_at = self._hits.get(key, (0, now + window))
            if now >= reset_at:
                count, reset_at = 0, now + window
            count += 1
            self._hits[key] = (count, reset_at)
            if len(self._hits) > 50_000:  # opportunistic cleanup
                self._hits = {k: v for k, v in self._hits.items() if v[1] > now}
            return count

    async def reset(self) -> None:
        self._hits.clear()


class _RedisBackend:
    def __init__(self, url: str) -> None:
        import redis.asyncio as redis

        self._r = redis.from_url(url)

    async def hit(self, key: str, window: int) -> int:
        bucket = f"rl:{key}:{int(time.time() // window)}"
        pipe = self._r.pipeline()
        pipe.incr(bucket)
        pipe.expire(bucket, window + 1)
        count, _ = await pipe.execute()
        return int(count)

    async def reset(self) -> None:
        async for k in self._r.scan_iter("rl:*"):
            await self._r.delete(k)


backend = _RedisBackend(settings.redis_url) if settings.redis_url else _MemoryBackend()


def client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for")
    if fwd:
        return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


class RateLimit:
    """FastAPI dependency: `Depends(RateLimit("login", limit=5, window=60))`.
    Keys on authenticated user when available, else client IP."""

    def __init__(self, scope: str, *, limit: int, window: int = 60) -> None:
        self.scope, self.limit, self.window = scope, limit, window

    async def __call__(self, request: Request) -> None:
        if settings.environment == "test" and not request.headers.get("x-test-ratelimit"):
            return
        ident = getattr(request.state, "user_id", None) or client_ip(request)
        count = await backend.hit(f"{self.scope}:{ident}", self.window)
        if count > self.limit:
            raise RateLimited("Too many requests, slow down", details={"retry_after": self.window})
