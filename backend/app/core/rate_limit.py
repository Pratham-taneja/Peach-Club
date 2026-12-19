"""Two-layer abuse protection: Redis fixed-window rate limiter with per-process fallback (plan D5 / failsafe F4).

Edge WAF rate limits sit in front of the API and hold even during a Redis outage. Inside the API, this limiter
enforces fine-grained per-IP, per-creator and per-account limits, falling back to a bounded in-memory window if
Redis is unavailable so traffic never bypasses limits or returns 500.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from http import HTTPStatus

import structlog
from fastapi import Request
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.errors import AppError, ErrorCode
from app.core.redis import RedisCircuit

log = structlog.get_logger(__name__)

# Atomic fixed-window counter: sets expiry only when the key is created so a crash never leaves a permanent key.
_FIXED_WINDOW_LUA = """
local current = redis.call("INCR", KEYS[1])
if current == 1 then
    redis.call("EXPIRE", KEYS[1], ARGV[1])
end
local ttl = redis.call("TTL", KEYS[1])
if ttl < 0 then
    redis.call("EXPIRE", KEYS[1], ARGV[1])
    ttl = tonumber(ARGV[1])
end
return {current, ttl}
"""

_FALLBACK_MAX_KEYS = 10_000


@dataclass(frozen=True, slots=True)
class RateLimitResult:
    allowed: bool
    count: int
    retry_after: int


class InMemoryWindowLimiter:
    """Bounded per-process fixed-window fallback used only when Redis is unreachable."""

    def __init__(self, *, max_keys: int = _FALLBACK_MAX_KEYS) -> None:
        self._max_keys = max_keys
        self._lock = asyncio.Lock()
        self._buckets: dict[str, tuple[int, float]] = {}

    async def hit(self, key: str, limit: int, window_seconds: int) -> RateLimitResult:
        now = time.monotonic()
        async with self._lock:
            if len(self._buckets) >= self._max_keys:
                self._prune(now)
            count, expires_at = self._buckets.get(key, (0, now + window_seconds))
            if now >= expires_at:
                count = 0
                expires_at = now + window_seconds
            count += 1
            self._buckets[key] = (count, expires_at)
            retry_after = max(1, math.ceil(expires_at - now))
            return RateLimitResult(allowed=count <= limit, count=count, retry_after=retry_after)

    def _prune(self, now: float) -> None:
        expired = [k for k, (_, exp) in self._buckets.items() if now >= exp]
        for k in expired:
            del self._buckets[k]
        if len(self._buckets) >= self._max_keys:
            # Drop oldest entries by expiry if still above cap under hostile traffic.
            oldest = sorted(self._buckets.items(), key=lambda item: item[1][1])[: len(self._buckets) // 2]
            for k, _ in oldest:
                del self._buckets[k]


class RateLimiter:
    """Redis-backed fixed-window limiter with automatic in-memory fallback on Redis errors.

    While the shared :class:`RedisCircuit` is open (a recent Redis failure), Redis is skipped entirely, so an
    outage costs one timeout per process every few seconds rather than one per request.
    """

    def __init__(self, redis: Redis | None, circuit: RedisCircuit | None = None) -> None:
        self._redis = redis
        self._circuit = circuit or RedisCircuit()
        self._fallback = InMemoryWindowLimiter()
        self._script = redis.register_script(_FIXED_WINDOW_LUA) if redis is not None else None
        self._last_fallback_warn = -math.inf  # not 0.0: monotonic time can be under 30 s on a fresh host

    async def hit(self, scope: str, identifier: str, *, limit: int, window_seconds: int) -> RateLimitResult:
        now_epoch = int(time.time())
        window_bucket = now_epoch // window_seconds
        remaining_window = max(1, window_seconds - (now_epoch % window_seconds))
        key = f"pc:rl:{scope}:{identifier}:{window_bucket}"
        if self._script is not None and not self._circuit.is_open:
            try:
                raw_count, raw_ttl = await self._script(keys=[key], args=[remaining_window])
                count = int(raw_count)
                ttl = max(1, int(raw_ttl))
                return RateLimitResult(allowed=count <= limit, count=count, retry_after=ttl)
            except RedisError as exc:
                self._circuit.record_failure()
                now = time.monotonic()
                if now - self._last_fallback_warn >= 30.0:
                    self._last_fallback_warn = now
                    log.warning("rate_limit_redis_fallback", scope=scope, error_type=type(exc).__name__)
        return await self._fallback.hit(key, limit=limit, window_seconds=window_seconds)


def client_ip_key(request: Request) -> str:
    return request.client.host if request.client else "unknown"


def get_rate_limiter(request: Request) -> RateLimiter:
    limiter: RateLimiter | None = getattr(request.app.state, "rate_limiter", None)
    if limiter is None:
        limiter = RateLimiter(None)
        request.app.state.rate_limiter = limiter
    return limiter


def rate_limit_dependency(
    scope: str,
    *,
    limit: int,
    window_seconds: int,
    key_fn: Callable[[Request], str] = client_ip_key,
) -> Callable[[Request], Awaitable[None]]:
    """FastAPI ``Depends(...)`` enforcing a fixed-window rate limit."""

    async def _enforce(request: Request) -> None:
        limiter = get_rate_limiter(request)
        result = await limiter.hit(scope, key_fn(request), limit=limit, window_seconds=window_seconds)
        if not result.allowed:
            raise AppError(
                ErrorCode.RATE_LIMITED,
                "Too many requests. Please slow down.",
                HTTPStatus.TOO_MANY_REQUESTS,
                headers={"Retry-After": str(result.retry_after)},
            )

    return _enforce
