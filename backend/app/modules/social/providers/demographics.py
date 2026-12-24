"""Fetching optional audience breakdowns, shared by all providers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable

import structlog

from app.modules.social.providers.base import DemographicSet, ProviderError

log = structlog.get_logger(__name__)


async def collect_demographics(
    fetches: Iterable[Callable[[], Awaitable[list[DemographicSet]]]],
) -> list[DemographicSet]:
    """Run the fetches in order and keep what works. Breakdowns are extra: missing ones never fail a sync.

    - Refused (e.g. the audience is too small): skip that one.
    - Platform trouble: stop, rather than wait out a timeout for each remaining call. The creator's previous
      breakdowns stay visible, and the next sync tries again.
    - Expired token: raise, because the account must be reconnected.
    """
    collected: list[DemographicSet] = []
    for fetch in fetches:
        try:
            collected += [item for item in await fetch() if item.data]
        except ProviderError as error:
            if error.auth_error:
                raise
            if error.transient:
                log.warning("demographics_incomplete", platform=error.platform.value, kind=error.kind.value)
                break
    return collected
