"""Short-lived secrets in Redis, encrypted, so reading Redis alone reveals nothing (docs/M5-DESIGN.md).

Used for sign-ins that aren't finished yet (they hold platform tokens) and for 2FA secrets not yet confirmed.
"""

from __future__ import annotations

from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.crypto import TokenCipher
from app.core.redis import RedisCircuit


class SealedStore:
    """Every method raises ``RedisError`` while Redis is down, at once if the shared circuit is open."""

    def __init__(
        self, redis: Redis, circuit: RedisCircuit, cipher: TokenCipher, *, prefix: str, ttl_seconds: int
    ) -> None:
        self._redis = redis
        self._circuit = circuit
        self._cipher = cipher
        self._prefix = prefix
        self.ttl_seconds = ttl_seconds

    async def put(self, key: str, value: str) -> None:
        self._circuit.check()
        try:
            await self._redis.set(f"{self._prefix}:{key}", self._cipher.encrypt(value), ex=self.ttl_seconds)
        except RedisError:
            self._circuit.record_failure()
            raise

    async def get(self, key: str) -> str | None:
        self._circuit.check()
        try:
            sealed = await self._redis.get(f"{self._prefix}:{key}")
        except RedisError:
            self._circuit.record_failure()
            raise
        if not isinstance(sealed, str):
            return None
        try:
            return self._cipher.decrypt(sealed)
        except ValueError:  # written with a key that has been retired: treat it as expired
            return None

    async def delete(self, key: str) -> None:
        self._circuit.check()
        try:
            await self._redis.delete(f"{self._prefix}:{key}")
        except RedisError:
            self._circuit.record_failure()
            raise
