"""Where database credentials come from: a URL (local dev) or AWS Secrets Manager (spec section 8.2).

Credentials are looked up **every time the pool opens a new connection**, not once at startup. That matters in
production: Secrets Manager rotates passwords, and an engine that captured the old password at boot would fail
every new connection after a rotation. :class:`SecretsManagerCredentials` caches the secret for a few minutes and
re-reads it on an authentication failure, so a rotation costs at most one failed connect attempt.

It also means a deploy doesn't need AWS to be reachable to *start*: the first real query fetches the secret.
"""

from __future__ import annotations

import asyncio
import json
import time
from dataclasses import dataclass, field
from typing import Any, Protocol

import structlog
from pydantic import SecretStr
from sqlalchemy.engine import make_url

log = structlog.get_logger(__name__)


class DatabaseConfigError(RuntimeError):
    """Credentials are missing or malformed. The message never contains a secret value."""


@dataclass(frozen=True, slots=True)
class DbCredentials:
    user: str
    password: SecretStr = field(repr=False)
    host: str
    port: int
    database: str

    def connect_kwargs(self) -> dict[str, Any]:
        return {
            "user": self.user,
            "password": self.password.get_secret_value(),
            "host": self.host,
            "port": self.port,
            "database": self.database,
        }


class CredentialSource(Protocol):
    async def get(self) -> DbCredentials: ...

    def invalidate(self) -> None:
        """Forget cached credentials (called after the database rejects them)."""


class UrlCredentials:
    """Credentials from ``DATABASE_URL`` / ``MIGRATION_DATABASE_URL``."""

    def __init__(self, url: SecretStr) -> None:
        parsed = make_url(url.get_secret_value())
        if not (parsed.username and parsed.host and parsed.database):
            raise DatabaseConfigError("The database URL needs a user, host and database name.")
        self._credentials = DbCredentials(
            user=parsed.username,
            password=SecretStr(parsed.password or ""),
            host=parsed.host,
            port=parsed.port or 5432,
            database=parsed.database,
        )

    async def get(self) -> DbCredentials:
        return self._credentials

    def invalidate(self) -> None:
        return None  # a URL can't change at runtime


class SecretsManagerCredentials:
    """Credentials from a Secrets Manager secret whose JSON holds ``username, password, host, port, dbname``.

    - Cached for ``cache_seconds``; concurrent callers share one fetch (no stampede when many connections open).
    - If a re-read fails but older credentials are cached, keep using them: a Secrets Manager blip must not take
      the database down with it.
    - boto3 is imported lazily and its blocking calls run in a worker thread (spec section 3.5).
    """

    def __init__(self, secret_arn: str, region: str, cache_seconds: int = 300) -> None:
        self._secret_arn = secret_arn
        self._region = region
        self._cache_seconds = cache_seconds
        self._cached: DbCredentials | None = None
        # None means "re-read on the next get()". Not 0.0: time.monotonic() counts from boot on Linux, so on a
        # host up for less than cache_seconds a 0.0 timestamp would still look fresh.
        self._fetched_at: float | None = None
        self._lock = asyncio.Lock()
        self._client: Any = None

    async def get(self) -> DbCredentials:
        if self._cached is not None and not self._expired():
            return self._cached
        async with self._lock:
            if self._cached is not None and not self._expired():
                return self._cached  # another caller refreshed while we waited
            try:
                self._cached = await asyncio.to_thread(self._fetch)
                self._fetched_at = time.monotonic()
            except Exception:
                if self._cached is None:
                    raise
                log.warning("db_secret_refresh_failed_using_cached")
            return self._cached

    def invalidate(self) -> None:
        self._fetched_at = None  # keep the old value as a fallback, but re-read on the next get()

    def _expired(self) -> bool:
        return self._fetched_at is None or time.monotonic() - self._fetched_at >= self._cache_seconds

    def _fetch(self) -> DbCredentials:
        if self._client is None:
            import boto3  # noqa: PLC0415 - lazy on purpose: only AWS deployments pay for importing boto3

            self._client = boto3.client("secretsmanager", region_name=self._region)
        response = self._client.get_secret_value(SecretId=self._secret_arn)
        return parse_secret(response["SecretString"])


def parse_secret(secret_string: str) -> DbCredentials:
    """Parse the RDS-style secret JSON. Errors name the missing keys, never the values."""
    try:
        data = json.loads(secret_string)
    except json.JSONDecodeError:
        raise DatabaseConfigError("The database secret is not valid JSON.") from None
    if not isinstance(data, dict):
        raise DatabaseConfigError("The database secret must be a JSON object.")
    missing = [key for key in ("username", "password", "host", "dbname") if not data.get(key)]
    if missing:
        raise DatabaseConfigError(f"The database secret is missing: {', '.join(missing)}.")
    try:
        port = int(data.get("port") or 5432)
    except (TypeError, ValueError):
        raise DatabaseConfigError("The database secret has an invalid port.") from None
    return DbCredentials(
        user=str(data["username"]),
        password=SecretStr(str(data["password"])),
        host=str(data["host"]),
        port=port,
        database=str(data["dbname"]),
    )
