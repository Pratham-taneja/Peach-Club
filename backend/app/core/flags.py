"""Kill switches (plan failsafe F3).

Operators flip these to pause sign-ups, a single platform, or background syncing without a deploy. The live
values move to the Postgres ``feature_flags`` table in M2 (a ``FlagSource`` backed by the database, cached for
15 s per process and failing closed for sign-ups). Until then they come from settings.

Callers depend on the :class:`FlagSource` protocol, so swapping the source changes no call sites.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

from app.core.config import Settings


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


class FlagSource(Protocol):
    async def get(self) -> FeatureFlags: ...


class SettingsFlagSource:
    """Flags from environment settings. Used until the database-backed source lands in M2."""

    def __init__(self, settings: Settings) -> None:
        self._flags = FeatureFlags(
            signups_enabled=settings.flag_signups_enabled,
            instagram_enabled=settings.flag_instagram_enabled,
            youtube_enabled=settings.flag_youtube_enabled,
            sync_enabled=settings.flag_sync_enabled,
        )

    async def get(self) -> FeatureFlags:
        return self._flags
