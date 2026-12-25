"""The durable sync schedule: claiming, the lease, guarded writes and the quota ledger (docs/M6-DESIGN.md section 2)."""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta

import pytest

from app.modules.social import schedule
from app.modules.social.providers.base import Platform
from tests.social_support import Store

YT, IG = Platform.YOUTUBE, Platform.INSTAGRAM


def ago(**time: float) -> datetime:
    return datetime.now(UTC) - timedelta(**time)


async def test_a_new_account_is_a_first_sync_and_due_at_once(store: Store) -> None:
    account = await store.account()
    (claim,) = await schedule.claim(store.db, YT, limit=8, first=True)
    assert (claim.id, claim.first) == (account, True)
    row = await store.row(account)
    assert row is not None
    assert row["sync_attempt_id"] == claim.attempt
    assert timedelta(minutes=14) < row["sync_lease_until"] - datetime.now(UTC) <= timedelta(minutes=15)


async def test_many_workers_never_claim_the_same_account(store: Store) -> None:
    for _ in range(30):
        await store.account()
    claims = await asyncio.gather(*(schedule.claim(store.db, YT, limit=5, first=True) for _ in range(8)))
    ids = [claim.id for batch in claims for claim in batch]
    assert len(ids) == len(set(ids)) == 30


async def test_claims_only_what_is_due_active_free_and_of_that_platform(store: Store) -> None:
    wanted = await store.account(sync_priority=0)
    await store.account(IG, sync_priority=0)
    await store.account(sync_priority=2)
    await store.account(sync_priority=0, next_sync_at=ago(hours=-1))
    await store.account(sync_priority=0, status="needs_reconnect")
    await store.account(sync_priority=0, sync_lease_until=ago(minutes=-5))
    assert [c.id for c in await schedule.claim(store.db, YT, limit=8, first=False)] == [wanted]


async def test_a_crashed_workers_account_is_claimed_again_after_the_lease(store: Store) -> None:
    account = await store.account()
    (first,) = await schedule.claim(store.db, YT, limit=1, first=True)
    assert await schedule.claim(store.db, YT, limit=1, first=True) == []
    await store.conn.execute("UPDATE social_accounts SET sync_lease_until = now() - interval '1 s'")
    (second,) = await schedule.claim(store.db, YT, limit=1, first=True)
    assert second.id == account
    assert not await schedule.write(store.db, first, sync_failures=9)  # the slow first worker comes too late
    assert await schedule.write(store.db, second, sync_failures=1)
    assert await store.get(account, "sync_failures") == 1


async def test_update_now_goes_before_routine_and_then_the_longest_waiting(store: Store) -> None:
    newer = await store.account(sync_priority=0, next_sync_at=ago(hours=1))
    older = await store.account(sync_priority=0, next_sync_at=ago(hours=9))
    pressed = await store.account(sync_priority=1, next_sync_at=ago(seconds=1))
    order = [(await schedule.claim(store.db, YT, limit=1, first=False))[0].id for _ in range(3)]
    assert order == [pressed, older, newer]


@pytest.mark.parametrize("change", ["status = 'revoked'", "sync_attempt_id = NULL"])
async def test_a_write_is_thrown_away_once_the_account_changed(store: Store, change: str) -> None:
    account = await store.account()
    (claim,) = await schedule.claim(store.db, YT, limit=1, first=True)
    await store.conn.execute(f"UPDATE social_accounts SET {change} WHERE id = $1", account)  # noqa: S608
    assert not await schedule.write(store.db, claim, access_token_enc="stolen back")
    assert await store.get(account, "access_token_enc") != "stolen back"


async def test_a_claim_hides_its_tokens(store: Store) -> None:
    await store.account()
    (claim,) = await schedule.claim(store.db, YT, limit=1, first=True)
    assert "v1:k1" not in repr(claim)


async def test_quota_starts_a_new_day_by_itself_and_never_overspends(store: Store) -> None:
    got = await asyncio.gather(*(schedule.reserve(store.db, YT, 3, limit=10) for _ in range(10)))
    assert sorted(got) == [False] * 7 + [True] * 3
    row = await store.conn.fetchrow("SELECT * FROM provider_quota_usage")
    assert row is not None
    pacific = await store.conn.fetchval("SELECT (now() AT TIME ZONE 'America/Los_Angeles')::date")
    assert (row["bucket"], row["units_used"], row["quota_day"]) == ("app", 9, pacific)


async def test_a_limit_below_one_sync_reserves_nothing(store: Store) -> None:
    assert not await schedule.reserve(store.db, YT, 3, limit=2)
    assert await store.conn.fetchval("SELECT count(*) FROM provider_quota_usage") == 0


async def test_the_claim_uses_its_index_even_when_the_other_platform_is_stuck(store: Store) -> None:
    creator = await store.creator()
    await store.conn.execute(
        "INSERT INTO social_accounts (creator_id, platform, platform_user_id, access_token_enc, next_sync_at) "
        "SELECT $1, 'youtube', 'bulk-' || g, 'x', now() - interval '9 h' FROM generate_series(1, 3000) g",
        creator,
    )
    await store.account(IG)
    plan = await store.conn.fetch(
        "EXPLAIN SELECT id FROM social_accounts WHERE status = 'active' AND platform = 'instagram' AND "
        "sync_priority = 2 AND next_sync_at <= now() ORDER BY sync_priority DESC, next_sync_at LIMIT 4"
    )
    assert "ix_social_accounts_claim" in "\n".join(line[0] for line in plan)
