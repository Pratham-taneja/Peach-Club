"""One sync from claim to saved numbers, and what happens when it fails (docs/M6-DESIGN.md section 2)."""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal
from typing import Any

import pytest
from sqlalchemy.exc import DataError, OperationalError

from app.modules.social import schedule, sync
from app.modules.social.providers.base import ErrorKind, MonthViews, Platform, Post
from app.modules.social.sync import SyncContext
from tests.conftest import make_settings
from tests.social_support import CIPHER, FakePlatform, Store, provider_error

YT, IG = Platform.YOUTUBE, Platform.INSTAGRAM


def context(store: Store, *platforms: FakePlatform, **settings: Any) -> SyncContext:
    values = {"yt_reporting_terms_accepted": True} | settings
    providers: Any = {fake.platform: fake for fake in platforms}
    return SyncContext(make_settings(**values), providers, store.db, CIPHER)


async def run(store: Store, ctx: SyncContext, platform: Platform = YT, *, first: bool = True) -> sync.Result:
    (claim,) = await schedule.claim(store.db, platform, limit=1, first=first)
    return await sync.sync_account(ctx, claim)


def minutes_until(when: datetime) -> float:
    return (when - datetime.now(UTC)).total_seconds() / 60


async def test_a_sync_saves_numbers_audience_and_profile(store: Store) -> None:
    account = await store.account()
    assert await run(store, context(store, FakePlatform(YT))) is sync.Result.SAVED
    row = await store.row(account)
    assert row is not None
    assert (row["username"], row["display_name"]) == ("new-name", "New Name")
    assert (row["sync_priority"], row["sync_attempt_id"], row["sync_lease_until"]) == (0, None, None)
    assert 23 * 60 <= minutes_until(row["next_sync_at"]) <= 25 * 60
    assert minutes_until(row["last_synced_at"]) == pytest.approx(0, abs=1)

    snapshot = await store.conn.fetchrow("SELECT * FROM metric_snapshots WHERE social_account_id = $1", account)
    assert snapshot is not None
    assert (snapshot["followers"], snapshot["content_count"], snapshot["sample_size"]) == (5000, 42, 15)
    assert (snapshot["avg_views"], snapshot["er_by_followers"]) == (Decimal("1000.5"), Decimal("0.048212"))
    assert json.loads(snapshot["by_format"])["long"]["avg_views"] == 1000.5
    assert snapshot["raw"] is None  # nothing reads it, and YouTube wouldn't let us keep it (section 4)

    rows = await store.conn.fetch("SELECT * FROM audience_demographics WHERE social_account_id = $1", account)
    audience = {row["dimension"]: json.loads(row["data"]) for row in rows}
    assert audience["gender"] == [{"key": "female", "value": 7, "pct": 70.0}]  # one label for both platforms
    assert audience["country"] == [{"key": "IN", "value": 9, "pct": 90.0}]


def video(name: str, views: int) -> Post:
    return Post(name, datetime.now(UTC), "shorts", "Title", None, None, views, None, None)


async def test_a_sync_replaces_the_posts_and_corrects_the_months(store: Store) -> None:
    account, other = await store.account(), await store.account(IG)
    fake = FakePlatform(YT, posts=[video("a", 1), video("b", 2)])
    fake.months = [MonthViews(date(2026, 10, 1), 10), MonthViews(date(2026, 11, 1), 20)]
    await run(store, context(store, fake))
    reels = FakePlatform(IG, posts=[video("a", 9)], months=[MonthViews(date(2026, 11, 1), 9)])
    await run(store, context(store, reels), IG)

    fake.posts, fake.months = [video("b", 5), video("c", 3), video("c", 3)], [MonthViews(date(2026, 11, 1), 25)]
    await store.conn.execute("UPDATE social_accounts SET next_sync_at = now() WHERE id = $1", account)
    await run(store, context(store, fake), first=False)

    async def rows(query: str, whose: uuid.UUID) -> list[tuple[Any, ...]]:
        return [tuple(row) for row in await store.conn.fetch(query, whose)]

    posts = "SELECT post_id, views FROM account_posts WHERE social_account_id = $1 ORDER BY 1"
    months = "SELECT month, views FROM monthly_views WHERE social_account_id = $1 ORDER BY 1"
    assert await rows(posts, account) == [("b", 5), ("c", 3)]
    assert await rows(months, account) == [(date(2026, 10, 1), 10), (date(2026, 11, 1), 25)]
    assert await rows(posts, other) == [("a", 9)]  # the same id on another platform is another post
    assert await rows(months, other) == [(date(2026, 11, 1), 9)]


async def test_without_youtubes_extra_terms_no_own_calculations_are_stored(store: Store) -> None:
    account = await store.account()
    await run(store, context(store, FakePlatform(YT), yt_reporting_terms_accepted=False))
    row = await store.conn.fetchrow("SELECT * FROM metric_snapshots WHERE social_account_id = $1", account)
    assert row is not None
    assert (row["followers"], row["content_count"], row["sample_size"], row["by_format"]) == (5000, 42, 0, "{}")
    assert {row[name] for name in ("avg_views", "median_views", "er_by_followers", "er_by_views")} == {None}


async def test_instagram_needs_no_extra_terms_and_no_quota(store: Store) -> None:
    account = await store.account(IG)
    await run(store, context(store, FakePlatform(IG), yt_reporting_terms_accepted=False), IG)
    row = await store.conn.fetchrow("SELECT * FROM metric_snapshots WHERE social_account_id = $1", account)
    assert row is not None
    assert row["avg_views"] is not None
    assert await store.conn.fetchval("SELECT count(*) FROM provider_quota_usage") == 0


async def test_refreshed_tokens_are_saved_even_if_the_rest_fails(store: Store) -> None:
    account = await store.account()
    fake = FakePlatform(YT, must_refresh=True, fail={"content": provider_error(YT, ErrorKind.UNAVAILABLE)})
    assert await run(store, context(store, fake)) is sync.Result.FAILED
    assert fake.tokens_used == ["refresh", "fresh-access", "fresh-access"]
    assert CIPHER.decrypt(await store.get(account, "access_token_enc")) == "fresh-access"
    assert CIPHER.decrypt(await store.get(account, "refresh_token_enc")) == "fresh"
    assert await store.count("metric_snapshots", account) == 0


@pytest.mark.parametrize("step", ["refresh", "content"])
async def test_disconnecting_during_a_sync_wins(store: Store, step: str) -> None:
    account = await store.account()
    fake = FakePlatform(YT, must_refresh=True, pause={step: asyncio.Event()})
    job = asyncio.create_task(run(store, context(store, fake)))
    await fake.reached.wait()
    await store.conn.execute(
        "UPDATE social_accounts SET status = 'revoked', access_token_enc = NULL, refresh_token_enc = NULL"
    )
    fake.pause[step].set()
    assert await job is sync.Result.SUPERSEDED
    row = await store.row(account)
    assert row is not None
    assert (row["status"], row["access_token_enc"], row["username"]) == ("revoked", None, "old-name")
    assert await store.count("metric_snapshots", account) == 0


# --- Failures -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("kind", "failures", "low", "high"),
    [
        (ErrorKind.UNAVAILABLE, 0, 4, 6),
        (ErrorKind.UNAVAILABLE, 1, 12, 18),
        (ErrorKind.RATE_LIMITED, 2, 48, 72),
        (ErrorKind.UNAVAILABLE, 3, 192, 288),
        (ErrorKind.UNAVAILABLE, 50, 192, 288),  # a long outage: every 4 hours, not once a day
        (ErrorKind.NO_ACCOUNT, 50, 1152, 1728),  # won't change by itself: once a day
        (ErrorKind.MISCONFIGURED, 0, 48, 72),
    ],
)
async def test_waits_longer_after_each_failure(
    store: Store, kind: ErrorKind, failures: int, low: float, high: float
) -> None:
    account = await store.account(sync_failures=failures)
    await store.snapshot(account, days_ago=1)
    await run(store, context(store, FakePlatform(YT, fail={"profile": provider_error(YT, kind)})))
    row = await store.row(account)
    assert row is not None
    assert low <= minutes_until(row["next_sync_at"]) <= high
    assert (row["status"], row["sync_problem"], row["sync_attempt_id"]) == ("active", kind.value, None)
    assert row["sync_failures"] == failures + (kind is not ErrorKind.MISCONFIGURED)  # that one is our own fault
    assert await store.count("metric_snapshots", account) == 1  # the last good numbers stay


async def test_waits_as_long_as_the_platform_asks_within_a_day(store: Store) -> None:
    for asked, minutes in ((7200, 120), (10**9, 24 * 60)):
        account = await store.account()
        fail = {"profile": provider_error(YT, ErrorKind.RATE_LIMITED, retry_after=asked)}
        await run(store, context(store, FakePlatform(YT, fail=fail)))
        assert minutes * 0.8 <= minutes_until(await store.get(account, "next_sync_at")) <= minutes * 1.2


async def test_a_broken_account_loses_its_place_at_the_front(store: Store) -> None:
    fake = FakePlatform(YT, fail={"profile": provider_error(YT, ErrorKind.NO_ACCOUNT)})
    for failures, priority in ((1, schedule.FIRST), (2, schedule.ROUTINE)):
        account = await store.account(sync_failures=failures)
        await run(store, context(store, fake))
        assert await store.get(account, "sync_priority") == priority


async def test_an_unexpected_error_or_a_hang_is_an_ordinary_failure(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = await store.account()
    assert await run(store, context(store, FakePlatform(YT, fail={"content": KeyError("bug")}))) is sync.Result.FAILED
    assert await store.get(account, "sync_problem") == "internal"
    monkeypatch.setattr(sync, "TIMEOUT_SECONDS", 0.05)
    account = await store.account()
    assert await run(store, context(store, FakePlatform(YT, pause={"content": asyncio.Event()}))) is sync.Result.FAILED
    assert await store.get(account, "sync_problem") == "unavailable"


async def test_missing_audience_reports_dont_stop_the_numbers(store: Store) -> None:
    account = await store.account()
    await store.audience(account, "age")
    await run(store, context(store, FakePlatform(YT, demographics=[])))
    assert await store.count("metric_snapshots", account) == 1
    assert await store.count("audience_demographics", account) == 1


# --- Access withdrawn ---------------------------------------------------------------------------------------------


async def test_refused_access_is_tried_once_more_before_disconnecting(store: Store) -> None:
    account = await store.account(sync_priority=0)
    ctx = context(store, FakePlatform(YT, fail={"profile": provider_error(YT, ErrorKind.AUTH)}))
    await run(store, ctx, first=False)
    row = await store.row(account)
    assert row is not None
    assert (row["status"], row["sync_problem"]) == ("active", "auth")
    assert row["access_token_enc"] is not None
    assert 48 <= minutes_until(row["next_sync_at"]) <= 72

    await store.conn.execute("UPDATE social_accounts SET next_sync_at = now()")
    assert await run(store, ctx, first=False) is sync.Result.WITHDRAWN
    row = await store.row(account)
    assert row is not None
    assert (row["status"], row["access_token_enc"], row["refresh_token_enc"]) == ("needs_reconnect", None, None)
    assert 5.9 <= minutes_until(row["delete_after"]) / 60 / 24 <= 6


async def test_another_failure_in_between_starts_over(store: Store) -> None:
    account = await store.account(sync_problem="unavailable", sync_failures=3)
    ctx = context(store, FakePlatform(YT, fail={"profile": provider_error(YT, ErrorKind.AUTH)}))
    await run(store, ctx)
    assert await store.get(account, "status") == "active"


async def test_a_wave_of_refusals_disconnects_nobody_more(store: Store, monkeypatch: pytest.MonkeyPatch) -> None:
    """If Google suddenly refuses everyone, that is Google's or our mistake: stop, keep the tokens, alert."""
    monkeypatch.setattr(sync, "WAVE_MINIMUM", 3)
    soon = datetime.now(UTC) + timedelta(days=5, hours=23, minutes=30)
    for _ in range(3):
        await store.account(status="needs_reconnect", delete_after=soon)
    account = await store.account(sync_problem="auth")
    ctx = context(store, FakePlatform(YT, fail={"profile": provider_error(YT, ErrorKind.AUTH)}))
    assert await run(store, ctx) is sync.Result.FAILED
    row = await store.row(account)
    assert row is not None
    assert (row["status"], row["sync_problem"]) == ("active", "auth")
    assert row["access_token_enc"] is not None

    await store.conn.execute("UPDATE social_accounts SET delete_after = delete_after - interval '1 day'")  # old ones
    await store.conn.execute("UPDATE social_accounts SET next_sync_at = now() WHERE status = 'active'")
    assert await run(store, ctx) is sync.Result.WITHDRAWN


# --- Quota --------------------------------------------------------------------------------------------------------


async def spend(store: Store, units: int) -> None:
    await store.conn.execute(
        "INSERT INTO provider_quota_usage (provider, bucket, quota_day, units_used) "
        "VALUES ('youtube', 'app', (now() AT TIME ZONE 'America/Los_Angeles')::date, $1)",
        units,
    )


async def test_new_creators_have_their_own_share_of_the_quota(store: Store) -> None:
    await spend(store, 6300)
    routine = await store.account(sync_priority=0)
    fake = FakePlatform(YT)
    ctx = context(store, fake)
    assert await run(store, ctx, first=False) is sync.Result.NO_QUOTA
    assert fake.calls == []
    row = await store.row(routine)
    assert row is not None
    assert (row["sync_attempt_id"], row["sync_failures"]) == (None, 0)
    midnight = await store.conn.fetchval(
        "SELECT (date_trunc('day', now() AT TIME ZONE 'America/Los_Angeles') + interval '1 day') "
        "AT TIME ZONE 'America/Los_Angeles'"
    )
    assert midnight <= row["next_sync_at"] <= midnight + timedelta(hours=3)

    await store.account()
    assert await run(store, ctx, first=True) is sync.Result.SAVED


async def test_when_google_itself_says_the_quota_is_gone(store: Store) -> None:
    account = await store.account()
    fail = {"profile": provider_error(YT, ErrorKind.QUOTA_EXHAUSTED)}
    assert await run(store, context(store, FakePlatform(YT, fail=fail))) is sync.Result.NO_QUOTA
    assert await store.get(account, "sync_failures") == 0


async def test_an_account_without_a_configured_platform_waits(store: Store) -> None:
    account = await store.account()
    (claim,) = await schedule.claim(store.db, YT, limit=1, first=True)
    assert await sync.sync_account(context(store), claim) is sync.Result.FAILED
    assert await store.get(account, "sync_problem") == "misconfigured"


async def test_a_stale_claim_changes_nothing(store: Store) -> None:
    account = await store.account()
    (claim,) = await schedule.claim(store.db, YT, limit=1, first=True)
    late = replace(claim, attempt=uuid.uuid4())
    assert await sync.sync_account(context(store, FakePlatform(YT)), late) is sync.Result.SUPERSEDED
    assert await store.count("metric_snapshots", account) == 0


@pytest.mark.parametrize("error", [OperationalError("", {}, Exception()), TimeoutError()])
async def test_an_unreachable_database_is_not_the_accounts_fault(
    store: Store, monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    account = await store.account()

    async def away(*_: Any) -> bool:
        raise error

    monkeypatch.setattr(sync, "_save", away)
    with pytest.raises(type(error)):
        await run(store, context(store, FakePlatform(YT)))
    row = await store.row(account)
    assert row is not None
    assert (row["sync_failures"], row["sync_problem"], row["sync_priority"]) == (0, None, 2)
    assert row["sync_lease_until"] is not None  # claimed again when this ends


async def test_numbers_the_database_refuses_are_not_retried_at_full_speed(
    store: Store, monkeypatch: pytest.MonkeyPatch
) -> None:
    account = await store.account(sync_failures=4)

    async def refused(*_: Any) -> bool:
        raise DataError("", {}, Exception())

    monkeypatch.setattr(sync, "_save", refused)
    assert await run(store, context(store, FakePlatform(YT))) is sync.Result.FAILED
    assert await store.get(account, "sync_problem") == "internal"
    assert minutes_until(await store.get(account, "next_sync_at")) > 12 * 60
