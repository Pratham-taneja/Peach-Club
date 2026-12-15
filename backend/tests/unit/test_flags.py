"""DbFlagSource caching and failure behaviour (plan F3), with the database read faked."""

from __future__ import annotations

import asyncio
from typing import Any

from app.core.flags import DbFlagSource, FeatureFlags

ON = FeatureFlags(signups_enabled=True, instagram_enabled=True, youtube_enabled=True, sync_enabled=True)
OFF_IG = FeatureFlags(signups_enabled=True, instagram_enabled=False, youtube_enabled=True, sync_enabled=True)


class FakeSource(DbFlagSource):
    def __init__(self, **kwargs: Any) -> None:
        self.now = 0.0
        super().__init__(sessionmaker=None, defaults=ON, clock=lambda: self.now, **kwargs)  # type: ignore[arg-type]
        self.reads = 0
        self.value = ON
        self.fail = False
        self.delay = 0.0

    async def _read(self) -> FeatureFlags:
        self.reads += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.fail:
            raise ConnectionError("db down")
        return self.value


async def test_cached_for_fifteen_seconds() -> None:
    source = FakeSource()
    assert await source.get() == ON
    source.value = OFF_IG
    source.now = 14.9
    assert await source.get() == ON
    source.now = 15.1
    assert await source.get() == OFF_IG
    assert source.reads == 2


async def test_cold_start_during_outage_fails_closed() -> None:
    source = FakeSource()
    source.fail = True
    assert await source.get() == FeatureFlags.all_closed()


async def test_outage_after_a_successful_read_keeps_the_last_value() -> None:
    source = FakeSource()
    await source.get()
    source.fail = True
    source.now = 20.0
    assert await source.get() == ON


async def test_failures_are_not_retried_on_every_request() -> None:
    source = FakeSource()
    source.fail = True
    for _ in range(10):
        await source.get()
    assert source.reads == 1  # backs off for a few seconds after a failure
    source.now = 6.0
    source.fail = False
    assert await source.get() == ON
    assert source.reads == 2


async def test_a_slow_database_read_times_out_and_fails_closed() -> None:
    source = FakeSource(read_timeout_seconds=0.05)
    source.delay = 1.0
    assert await source.get() == FeatureFlags.all_closed()


async def test_cache_expiry_under_load_causes_one_read_not_a_stampede() -> None:
    source = FakeSource()
    await source.get()
    source.now = 16.0
    source.delay = 0.05
    source.value = OFF_IG
    results = await asyncio.gather(*(source.get() for _ in range(50)))
    assert source.reads == 2
    # Requests that arrived during the refresh were served the previous value instead of waiting.
    assert set(results) <= {ON, OFF_IG}
    assert await source.get() == OFF_IG


async def test_cold_start_under_load_waits_for_a_single_read() -> None:
    source = FakeSource()
    source.delay = 0.05
    results = await asyncio.gather(*(source.get() for _ in range(50)))
    assert source.reads == 1
    assert set(results) == {ON}
