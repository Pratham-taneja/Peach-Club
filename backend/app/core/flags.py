"""Kill switches (plan failsafe F3).

Operators flip these to pause sign-ups, a single platform, or background syncing without a deploy:

    UPDATE feature_flags SET enabled = false, note = 'Meta review issue' WHERE name = 'instagram_enabled';

The live values are rows in the Postgres ``feature_flags`` table (not Redis, so a Redis outage can't flip them).
Each process caches them for 15 s. Callers depend on the :class:`FlagSource` protocol only.

When the table can't be read:

- with a cached value: keep using it (a database blip doesn't change behaviour);
- with no cached value (cold start during an outage): **fail closed**, i.e. no new sign-ups, OAuth starts or
  syncs. Logged-in reads don't consult flags and keep working.
"""

from __future__ import annotations

import asyncio
import time
from collections.abc import Callable
from dataclasses import dataclass, fields, replace
from datetime import datetime
from typing import Protocol

import structlog
from sqlalchemy import CheckConstraint, Text, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Mapped, mapped_column

from app.core.config import Settings
from app.db.base import Base

log = structlog.get_logger(__name__)

CACHE_SECONDS = 15.0
READ_TIMEOUT_SECONDS = 1.0  # a slow database must not slow down /auth/providers
RETRY_AFTER_FAILURE_SECONDS = 5.0  # don't hammer a database that just failed


@dataclass(frozen=True, slots=True)
class FeatureFlags:
    signups_enabled: bool
    instagram_enabled: bool
    youtube_enabled: bool
    sync_enabled: bool

    @classmethod
    def all_closed(cls) -> FeatureFlags:
        """What to assume when the real values can't be read: stop new sign-ups and OAuth, don't guess."""
        return cls(signups_enabled=False, instagram_enabled=False, youtube_enabled=False, sync_enabled=False)

    @classmethod
    def from_settings(cls, settings: Settings) -> FeatureFlags:
        return cls(
            signups_enabled=settings.flag_signups_enabled,
            instagram_enabled=settings.flag_instagram_enabled,
            youtube_enabled=settings.flag_youtube_enabled,
            sync_enabled=settings.flag_sync_enabled,
        )


FLAG_NAMES = tuple(field.name for field in fields(FeatureFlags))


class FeatureFlag(Base):
    """One kill switch. The migration seeds a row per flag; the app role can read but not change them."""

    __tablename__ = "feature_flags"
    __table_args__ = (CheckConstraint(f"name IN {FLAG_NAMES}", name="name"),)

    name: Mapped[str] = mapped_column(Text, primary_key=True)
    enabled: Mapped[bool]
    note: Mapped[str | None] = mapped_column(Text)  # why it was flipped, for the next person on call
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())


class FlagSource(Protocol):
    async def get(self) -> FeatureFlags: ...


class SettingsFlagSource:
    """Flags from environment settings: for development without a database, and for tests."""

    def __init__(self, settings: Settings) -> None:
        self._flags = FeatureFlags.from_settings(settings)

    async def get(self) -> FeatureFlags:
        return self._flags


class DbFlagSource:
    """Flags from the ``feature_flags`` table, cached per process.

    Under heavy traffic only one request per process re-reads the table when the cache expires; the others keep
    using the previous value meanwhile, so an expiry never causes a burst of identical queries.
    """

    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        defaults: FeatureFlags,
        *,
        cache_seconds: float = CACHE_SECONDS,
        read_timeout_seconds: float = READ_TIMEOUT_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._defaults = defaults  # used for any flag that has no row
        self._cache_seconds = cache_seconds
        self._read_timeout = read_timeout_seconds
        self._clock = clock
        self._value: FeatureFlags | None = None
        self._fresh_until = 0.0
        self._retry_at = 0.0
        self._lock = asyncio.Lock()

    async def get(self) -> FeatureFlags:
        if self._value is not None and (self._clock() < self._fresh_until or self._lock.locked()):
            return self._value  # fresh, or stale while another request refreshes it
        if self._clock() < self._retry_at:
            return self._value or FeatureFlags.all_closed()
        async with self._lock:
            now = self._clock()
            if self._value is not None and now < self._fresh_until:
                return self._value  # refreshed while we waited
            if now < self._retry_at:
                return self._value or FeatureFlags.all_closed()
            try:
                self._value = await asyncio.wait_for(self._read(), self._read_timeout)
                self._fresh_until = self._clock() + self._cache_seconds
            except Exception as exc:
                self._retry_at = self._clock() + RETRY_AFTER_FAILURE_SECONDS
                log.warning(
                    "feature_flags_read_failed",
                    error_type=type(exc).__name__,
                    fallback="cached" if self._value is not None else "all_closed",
                )
                return self._value or FeatureFlags.all_closed()
            return self._value

    async def _read(self) -> FeatureFlags:
        async with self._sessionmaker() as session:
            rows = (await session.execute(select(FeatureFlag.name, FeatureFlag.enabled))).all()
        stored = {name: enabled for name, enabled in rows if name in FLAG_NAMES}
        return replace(self._defaults, **stored)
