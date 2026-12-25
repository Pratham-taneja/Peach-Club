"""The worker loop: how many at once, kill switches, stopping, and that nothing brings it down."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest

from app import worker
from app.core.flags import FeatureFlags
from app.modules.social.providers.base import Platform
from app.modules.social.sync import SyncContext
from app.worker import Worker
from tests.conftest import make_settings
from tests.social_support import CIPHER, FakePlatform, Store

YT, IG = Platform.YOUTUBE, Platform.INSTAGRAM


class Flags:
    def __init__(self, **off: bool) -> None:
        on = dict.fromkeys(("signups_enabled", "instagram_enabled", "youtube_enabled", "sync_enabled"), True)
        self.now = FeatureFlags(**(on | off))

    async def get(self) -> FeatureFlags:
        return self.now


def build(store: Store, *platforms: FakePlatform, flags: Flags | None = None, tmp: Path) -> Worker:
    providers: Any = {fake.platform: fake for fake in platforms}
    ctx = SyncContext(make_settings(), providers, store.db, CIPHER)
    return Worker(ctx, flags or Flags(), heartbeat=tmp / "alive")


async def test_first_syncs_always_find_a_free_slot(store: Store, tmp_path: Path) -> None:
    for _ in range(12):
        await store.account(sync_priority=0)
    fake = FakePlatform(YT, pause={"profile": asyncio.Event()})
    running = build(store, fake, tmp=tmp_path)
    await running.tick()
    assert running.busy(YT) == worker.SLOTS[YT] - worker.KEPT_FOR_FIRST  # routine syncs leave some free
    for _ in range(5):
        await store.account()
    await running.tick()
    assert running.busy(YT) == worker.SLOTS[YT]
    fake.pause["profile"].set()
    await running.finish(timeout=5)
    assert await store.conn.fetchval("SELECT count(*) FROM metric_snapshots") == worker.SLOTS[YT]
    assert (tmp_path / "alive").exists()


@pytest.mark.parametrize("off", ["sync_enabled", "youtube_enabled"])
async def test_kill_switches_stop_syncing(store: Store, tmp_path: Path, off: str) -> None:
    await store.account()
    fake = FakePlatform(YT)
    running = build(store, fake, flags=Flags(**{off: False}), tmp=tmp_path)
    await running.tick()
    await running.finish(timeout=5)
    assert fake.calls == []


async def test_only_configured_platforms_are_claimed(store: Store, tmp_path: Path) -> None:
    account = await store.account(IG)
    running = build(store, FakePlatform(YT), tmp=tmp_path)
    await running.tick()
    assert await store.get(account, "sync_attempt_id") is None


async def test_without_quota_it_stops_claiming_for_a_while(store: Store, tmp_path: Path) -> None:
    await store.conn.execute(
        "INSERT INTO provider_quota_usage (provider, bucket, quota_day, units_used) "
        "VALUES ('youtube', 'app', (now() AT TIME ZONE 'America/Los_Angeles')::date, 9000)"
    )
    for _ in range(20):
        await store.account(sync_priority=0)
    running = build(store, FakePlatform(YT), tmp=tmp_path)
    for _ in range(3):
        await running.tick()
        await running.finish(timeout=5)
    waiting = await store.conn.fetchval("SELECT count(*) FROM social_accounts WHERE next_sync_at <= now()")
    assert waiting == 20 - (worker.SLOTS[YT] - worker.KEPT_FOR_FIRST)


async def test_stopping_gives_unfinished_accounts_back(store: Store, tmp_path: Path) -> None:
    account = await store.account()
    running = build(store, FakePlatform(YT, pause={"profile": asyncio.Event()}), tmp=tmp_path)
    await running.tick()
    await running.finish(timeout=0.05)
    row = await store.row(account)
    assert row is not None
    assert (row["sync_lease_until"], row["sync_attempt_id"], row["sync_failures"]) == (None, None, 0)


async def test_the_loop_survives_a_database_outage_and_stops_when_told(
    store: Store, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(worker, "POLL_SECONDS", 0.01)
    running = build(store, FakePlatform(YT), tmp=tmp_path)
    ticks = 0

    async def tick() -> None:
        nonlocal ticks
        ticks += 1
        if ticks == 1:
            raise OSError("database is away")
        stop.set()

    stop = asyncio.Event()
    monkeypatch.setattr(running, "tick", tick)
    await asyncio.wait_for(running.run(stop), 5)
    assert ticks == 2


async def test_the_purge_runs_hourly_even_while_syncing_is_off(store: Store, tmp_path: Path) -> None:
    past = datetime.now(UTC) - timedelta(minutes=1)
    running = build(store, FakePlatform(YT), flags=Flags(sync_enabled=False), tmp=tmp_path)
    first = await store.account(status="revoked", delete_after=past)
    await running.tick()
    await running.finish(timeout=5)
    assert await store.row(first) is None
    second = await store.account(status="revoked", delete_after=past)
    await running.tick()
    await running.finish(timeout=5)
    assert await store.row(second) is not None  # not again within the hour


def test_health_follows_the_heartbeat(tmp_path: Path) -> None:
    beat = tmp_path / "alive"
    assert not worker.is_alive(beat)
    beat.touch()
    assert worker.is_alive(beat)
    assert not worker.is_alive(beat, max_age_seconds=-1)
