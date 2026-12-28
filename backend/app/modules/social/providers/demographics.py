"""Fetching optional extras (audience breakdowns, views per month), shared by all providers."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable

import structlog

from app.modules.social.providers.base import DemographicSet, ErrorKind, MonthViews, ProviderError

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
    return [item for item in await _collect(fetches) if item.data]


async def collect_months(fetches: Iterable[Callable[[], Awaitable[list[MonthViews]]]]) -> list[MonthViews]:
    """The same for views per month."""
    return await _collect(fetches)


async def _collect[T](fetches: Iterable[Callable[[], Awaitable[list[T]]]]) -> list[T]:
    collected: list[T] = []
    for fetch in fetches:
        try:
            collected += await fetch()
        except ProviderError as error:
            if error.auth_error:
                raise
            if error.kind is not ErrorKind.REJECTED:  # e.g. an API not switched on: we have to see that
                log.warning("extras_incomplete", platform=error.platform.value, kind=error.kind.value)
            if error.transient:
                break
    return collected
