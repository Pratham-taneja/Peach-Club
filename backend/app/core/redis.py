"""Redis connection pool, readiness probe and outage circuit (spec section 8.1, plan failsafe F4).

Redis holds sessions and rate-limit counters. When it is unreachable:

- the rate limiter falls back to per-process counters (``app/core/rate_limit.py``);
- everything that needs a session answers "please try again" (503, ``app/core/errors.py``), never a 500. The sessions
  themselves are still there afterwards.

:class:`RedisCircuit` keeps an outage from slowing every request: after one failure, callers skip Redis for a few
seconds instead of each waiting out the socket timeout. Readiness always probes Redis directly.
"""

from __future__ import annotations

import time
from collections.abc import Callable

import redis.asyncio as redis_async
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError

SOCKET_TIMEOUT_SECONDS = 2.0
CIRCUIT_COOLDOWN_SECONDS = 5.0


def create_redis_client(redis_url: str, *, max_connections: int = 50) -> Redis:
    """Async client with short timeouts, so outages fail fast instead of hanging requests. Connects lazily."""
    return redis_async.from_url(
        redis_url,
        encoding="utf-8",
        decode_responses=True,
        socket_connect_timeout=SOCKET_TIMEOUT_SECONDS,
        socket_timeout=SOCKET_TIMEOUT_SECONDS,
        health_check_interval=30,
        max_connections=max_connections,
    )


async def check_redis_readiness(client: Redis) -> None:
    """Verify Redis responds to PING."""
    if not await client.ping():
        raise RuntimeError("Redis PING did not succeed.")


class RedisUnavailableError(RedisConnectionError):
    """Raised without touching the network while the circuit is open. A ``RedisError``, so callers handle it."""


class RedisCircuit:
    """Shared per process: one failure opens it for ``cooldown_seconds``, then the next call tries Redis again."""

    def __init__(
        self, cooldown_seconds: float = CIRCUIT_COOLDOWN_SECONDS, clock: Callable[[], float] = time.monotonic
    ) -> None:
        self._cooldown = cooldown_seconds
        self._clock = clock
        self._open_until = 0.0

    @property
    def is_open(self) -> bool:
        return self._clock() < self._open_until

    def record_failure(self) -> None:
        self._open_until = self._clock() + self._cooldown

    def check(self) -> None:
        if self.is_open:
            raise RedisUnavailableError("Redis circuit open")
