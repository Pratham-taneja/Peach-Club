"""What a sign-in does to an account that is being synced, was disconnected, or belongs to a deleted creator."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest

from app.core.errors import AppError, ErrorCode
from app.modules.auth import accounts
from app.modules.social import schedule
from app.modules.social.providers.base import Platform, Profile, TokenSet
from tests.social_support import CIPHER, Store

YT = Platform.YOUTUBE
TOKENS = TokenSet("new-access", expires_at=None, refresh_token="new-refresh")


async def known(store: Store, account: uuid.UUID) -> accounts.KnownAccount:
    async with store.db() as db:
        (found,) = await accounts.find_accounts(db, YT, [await store.get(account, "platform_user_id")])
    return found


async def sign_in(store: Store, account: uuid.UUID, *, reactivate: bool = False) -> bool:
    found = await known(store, account)
    async with store.db() as db:
        return await accounts.save_tokens(db, found, TOKENS, CIPHER, reactivate=reactivate)


async def test_a_sign_in_cancels_the_running_sync(store: Store) -> None:
    account = await store.account(connected_at=datetime(2026, 1, 1, tzinfo=UTC), sync_failures=2)
    (claim,) = await schedule.claim(store.db, YT, limit=1, first=True)
    assert await sign_in(store, account)
    assert not await schedule.write(store.db, claim, status="needs_reconnect", access_token_enc=None)
    row = await store.row(account)
    assert row is not None
    assert (row["status"], row["sync_lease_until"], row["sync_failures"]) == ("active", None, 0)
    assert datetime.now(UTC) - row["connected_at"] < timedelta(minutes=1)
    assert CIPHER.decrypt(row["access_token_enc"]) == "new-access"


async def test_a_sign_in_stops_the_planned_erasing_and_syncs_soon(store: Store) -> None:
    later = datetime.now(UTC) + timedelta(days=1)
    account = await store.account(
        status="needs_reconnect", access_token_enc=None, delete_after=later, next_sync_at=later, sync_priority=0
    )
    assert await sign_in(store, account)
    row = await store.row(account)
    assert row is not None
    assert (row["status"], row["delete_after"], row["sync_priority"]) == ("active", None, schedule.FIRST)
    assert row["next_sync_at"] <= datetime.now(UTC)


async def test_coming_back_does_not_use_the_quota_of_new_creators(store: Store) -> None:
    synced = datetime.now(UTC) - timedelta(hours=1)
    account = await store.account(status="revoked", sync_priority=0, last_synced_at=synced)
    await store.snapshot(account)
    assert await sign_in(store, account, reactivate=True)
    assert await store.get(account, "sync_priority") == schedule.REQUESTED
    assert await store.count("metric_snapshots", account) == 1


async def test_coming_back_after_a_deletion_request_starts_from_nothing(store: Store) -> None:
    account = await store.account(status="revoked", sync_priority=0, last_synced_at=datetime.now(UTC))
    await store.snapshot(account)
    for kind in ("deauthorize", "deletion"):
        await store.conn.execute(
            "INSERT INTO deletion_requests (code, kind, platform, request_hash, social_account_id) "
            "VALUES ($1, $1, 'youtube', $1, $2)",
            kind,
            account,
        )
    assert await sign_in(store, account, reactivate=True)
    row = await store.row(account)
    assert row is not None
    assert {row[name] for name in ("username", "display_name", "avatar_url", "last_synced_at")} == {None}
    assert row["sync_priority"] == schedule.FIRST  # the page says "Collecting your numbers"
    assert await store.count("metric_snapshots", account) == 0
    assert await store.conn.fetchval("SELECT count(*) FROM deletion_requests WHERE completed_at IS NULL") == 0


async def test_a_sign_in_after_refused_access_syncs_soon(store: Store) -> None:
    later = datetime.now(UTC) + timedelta(hours=1)
    account = await store.account(next_sync_at=later, sync_problem="auth", sync_priority=0)
    assert await sign_in(store, account)
    assert await store.get(account, "next_sync_at") <= datetime.now(UTC)
    assert await store.get(account, "sync_problem") is None


async def test_an_ordinary_sign_in_does_not_cause_a_sync(store: Store) -> None:
    later = datetime.now(UTC) + timedelta(hours=9)
    account = await store.account(next_sync_at=later, sync_priority=0)
    assert await sign_in(store, account)
    assert await store.get(account, "next_sync_at") == later


async def test_a_disconnected_account_comes_back_only_by_connecting(store: Store) -> None:
    account = await store.account(status="revoked", access_token_enc=None, delete_after=datetime.now(UTC))
    assert not await sign_in(store, account)
    assert await store.get(account, "status") == "revoked"
    assert await sign_in(store, account, reactivate=True)
    assert await store.get(account, "status") == "active"


@pytest.mark.parametrize("status", ["deleted", "suspended"])
async def test_no_account_is_saved_for_an_inactive_creator(store: Store, status: str) -> None:
    creator = await store.creator()
    account = await store.account(creator=creator)
    found = await known(store, account)  # looked up before the creator pressed "Delete my account"
    await store.conn.execute("UPDATE creators SET status = $1 WHERE id = $2", status, creator)
    async with store.db() as db:
        with pytest.raises(AppError) as saved:
            await accounts.save_tokens(db, found, TOKENS, CIPHER, reactivate=True)
    async with store.db() as db:
        profile = Profile("another-channel")
        with pytest.raises(AppError) as added:
            await accounts.add_account(db, creator, platform=YT, profile=profile, tokens=TOKENS, cipher=CIPHER)
    assert {saved.value.code, added.value.code} == {ErrorCode.ACCOUNT_INACTIVE}
    assert await store.conn.fetchval("SELECT count(*) FROM social_accounts WHERE creator_id = $1", creator) == 1


async def test_connecting_again_after_a_deletion_request_starts_empty(store: Store) -> None:
    """Meta was told to delete the data. Coming back must not bring the old numbers back."""
    account = await store.account(status="revoked", access_token_enc=None, delete_after=datetime.now(UTC))
    await store.snapshot(account, days_ago=1)
    await store.audience(account, "country")
    await store.conn.execute(
        "INSERT INTO deletion_requests (code, kind, platform, request_hash, social_account_id) "
        "VALUES ('c1', 'deletion', 'youtube', 'h1', $1)",
        account,
    )
    assert await sign_in(store, account, reactivate=True)
    assert await store.count("metric_snapshots", account) == 0
    assert await store.count("audience_demographics", account) == 0
    assert await store.conn.fetchval("SELECT completed_at IS NOT NULL FROM deletion_requests WHERE code = 'c1'")
