"""The hourly purge: what goes, what stays, and that a creator who came back in time loses nothing."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import delete

from app.modules.auth import accounts
from app.modules.social import removal
from app.modules.social.models import SocialAccount
from app.modules.social.providers.base import Platform, TokenSet
from tests.social_support import CIPHER, Store

YT, IG = Platform.YOUTUBE, Platform.INSTAGRAM
PAST = datetime.now(UTC) - timedelta(minutes=1)
LATER = datetime.now(UTC) + timedelta(days=1)


async def purge(store: Store, *, youtube_terms: bool = True) -> None:
    await removal.purge(store.db, youtube_terms=youtube_terms)


async def with_stats(store: Store, account: uuid.UUID) -> uuid.UUID:
    await store.snapshot(account)
    await store.audience(account, "country")
    await store.conn.execute(
        "INSERT INTO account_posts (social_account_id, post_id, published_at) VALUES ($1, 'p', now())", account
    )
    await store.conn.execute("INSERT INTO monthly_views VALUES ($1, '2026-11-01', 5)", account)
    return account


STATS = ("metric_snapshots", "audience_demographics", "account_posts", "monthly_views")


async def ask(store: Store, account: uuid.UUID, kind: str) -> None:
    await store.conn.execute(
        "INSERT INTO deletion_requests (code, kind, platform, request_hash, person_id, social_account_id) "
        "VALUES ($1, $1, 'youtube', $1, 'person', $2)",
        kind,
        account,
    )


async def exists(store: Store, creator: uuid.UUID) -> bool:
    return await store.conn.fetchval("SELECT count(*) FROM creators WHERE id = $1", creator) == 1


async def test_a_disconnected_account_goes_completely(store: Store) -> None:
    creator = await store.creator()
    gone = await with_stats(store, await store.account(creator=creator, status="revoked", delete_after=PAST))
    kept = await with_stats(store, await store.account(IG, creator=creator))
    waiting = await with_stats(store, await store.account(creator=creator, status="revoked", delete_after=LATER))
    await purge(store)
    assert await store.row(gone) is None
    for table in STATS:
        assert await store.count(table, gone) == 0
        for account in (kept, waiting):
            assert await store.count(table, account) == 1
    assert await exists(store, creator)


async def test_after_withdrawn_access_only_the_way_to_log_in_stays(store: Store) -> None:
    account = await store.account(
        status="needs_reconnect",
        delete_after=PAST,
        access_token_enc=None,
        refresh_token_enc=None,
        display_name="Asha",
        avatar_url="https://img.example/a",
        scopes=["read"],
        last_synced_at=PAST,
    )
    await with_stats(store, account)
    before = await store.row(account)
    await ask(store, account, "deauthorize")
    await purge(store)
    assert [await store.count(table, account) for table in STATS] == [0, 0, 0, 0]
    row = await store.row(account)
    assert row is not None
    assert before is not None
    erased = ("username", "display_name", "avatar_url", "last_synced_at", "delete_after")
    assert [row[name] for name in erased] == [None] * 5
    assert (row["scopes"], row["status"], row["platform_user_id"]) == (
        [],
        "needs_reconnect",
        before["platform_user_id"],
    )
    assert await store.count("metric_snapshots", account) + await store.count("audience_demographics", account) == 0
    request = await store.conn.fetchrow("SELECT * FROM deletion_requests")
    assert request is not None
    assert request["completed_at"] is not None
    assert request["person_id"] is None


async def test_the_creator_goes_with_their_last_account(store: Store) -> None:
    """Meta was asked to delete the only account's data."""
    creator = await store.creator()
    account = await store.account(creator=creator, status="revoked", delete_after=PAST)
    await ask(store, account, "deletion")
    await purge(store)
    assert not await exists(store, creator)
    assert await store.conn.fetchval("SELECT completed_at IS NOT NULL FROM deletion_requests")


async def test_two_workers_erasing_the_last_two_accounts_leave_no_creator_behind(store: Store) -> None:
    creator = await store.creator()
    both = [await store.account(p, creator=creator, status="revoked", delete_after=PAST) for p in (IG, YT)]
    last = max(both)  # the purge goes by id, so it starts with the other one
    async with store.db() as other_worker:
        await removal.lock_creator(other_worker, creator)
        await other_worker.execute(delete(SocialAccount).where(SocialAccount.id == last))
        running = asyncio.create_task(purge(store))
        await asyncio.sleep(0.3)  # without the lock, it would now see an account that is about to go
        await other_worker.commit()
    await running
    assert not await exists(store, creator)


async def test_deleted_creators_go_when_their_time_is_up(store: Store) -> None:
    gone = await store.creator(status="deleted", delete_after=PAST)
    account = await store.account(creator=gone, status="revoked", delete_after=LATER)
    waiting = await store.creator(status="deleted", delete_after=LATER)
    active = await store.creator()
    await purge(store)
    assert [await exists(store, creator) for creator in (gone, waiting, active)] == [False, True, True]
    assert await store.row(account) is None


async def test_more_than_one_batch(store: Store) -> None:
    creator = await store.creator()
    await store.account(creator=creator)
    for _ in range(removal.ACCOUNTS_AT_A_TIME * 2 + 1):
        await store.account(creator=creator, status="revoked", delete_after=PAST)
        await store.account(creator=creator, status="needs_reconnect", delete_after=PAST)
    await purge(store)
    assert await store.conn.fetchval("SELECT count(*) FROM social_accounts WHERE delete_after IS NOT NULL") == 0


@pytest.mark.parametrize("status", ["revoked", "needs_reconnect"])
async def test_connecting_again_at_the_same_moment_is_all_or_nothing(store: Store, status: str) -> None:
    """Whoever gets the lock first wins; an active account never loses its numbers afterwards."""
    for _ in range(10):
        creator = await store.creator()
        await store.account(IG, creator=creator)
        account = await with_stats(store, await store.account(creator=creator, status=status, delete_after=PAST))
        platform_id = await store.get(account, "platform_user_id")

        async def connect(platform_id: str = platform_id) -> bool:
            async with store.db() as db:
                (known,) = await accounts.find_accounts(db, YT, [platform_id])
                tokens = TokenSet("new", expires_at=None, refresh_token="new")
                return await accounts.save_tokens(db, known, tokens, CIPHER, reactivate=True)

        results: list[Any] = await asyncio.gather(connect(), purge(store), return_exceptions=True)
        row = await store.row(account)
        if row is None:
            assert results[0] is False or isinstance(results[0], ValueError)  # it was gone already: connect anew
        else:
            assert (results[0], row["status"], row["delete_after"]) == (True, "active", None)
            await purge(store)
            assert await store.get(account, "status") == "active"


# --- Retention ----------------------------------------------------------------------------------------------------


async def ages(store: Store, table: str, account: uuid.UUID) -> list[int]:
    rows = await store.conn.fetch(
        f"SELECT extract(day FROM now() - captured_at)::int AS age FROM {table} "  # noqa: S608
        "WHERE social_account_id = $1 ORDER BY 1",
        account,
    )
    return [row["age"] for row in rows]


@pytest.mark.parametrize(
    ("platform", "terms", "kept"),
    [(IG, False, [1, 31, 700]), (YT, True, [1, 31, 700]), (YT, False, [1])],
)
async def test_old_numbers_go(store: Store, platform: Platform, terms: bool, kept: list[int]) -> None:
    account = await store.account(platform, last_synced_at=PAST)
    for days in (1, 31, 700, 740):
        await store.snapshot(account, days_ago=days)
        await store.audience(account, "country", days_ago=days)
    await purge(store, youtube_terms=terms)
    assert await ages(store, "metric_snapshots", account) == kept
    assert await ages(store, "audience_demographics", account) == [1]


async def test_posts_nobody_could_refresh_go(store: Store) -> None:
    for platform in (YT, IG):
        account = await store.account(platform, last_synced_at=PAST)
        for days in (29, 31):
            await store.conn.execute(
                "INSERT INTO account_posts (social_account_id, post_id, published_at, captured_at) "
                "VALUES ($1, $2::int::text, now(), now() - make_interval(days => $2))",
                account,
                days,
            )
        await purge(store)
        assert await ages(store, "account_posts", account) == [29]


async def test_a_youtube_profile_nobody_could_refresh_goes(store: Store) -> None:
    long_ago = datetime.now(UTC) - timedelta(days=30, hours=1)
    stale = await store.account(last_synced_at=long_ago)
    instagram = await store.account(IG, last_synced_at=long_ago)
    fresh = await store.account(last_synced_at=PAST)
    await purge(store)
    assert [await store.get(account, "username") for account in (stale, instagram, fresh)] == [
        None,
        "old-name",
        "old-name",
    ]
