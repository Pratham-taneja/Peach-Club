"""The stats endpoints and "Update now", over HTTP (docs/M6-DESIGN.md sections 1 and 3)."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

import pytest
from sqlalchemy import event

from app.core.cookies import SESSION_COOKIE
from app.modules.social.providers.base import Platform
from tests.site_support import World, error_code, new_browser, person

ACCOUNTS = "/api/v1/me/social-accounts"


def joined(world: World, platform: Platform = Platform.INSTAGRAM) -> str:
    """A new creator, logged in. Returns the id of their account."""
    account = person(platform)
    world.sign_up(account, platform=platform)
    return str(world.sql("SELECT id FROM social_accounts WHERE platform_user_id = $1", account.id)[0]["id"])


def synced(world: World, account: str, days_ago: float = 0, **numbers: Any) -> None:
    values = {"followers": 5000, "avg_views": 800, "er_by_followers": 0.05, "sample_size": 12} | numbers
    names = ", ".join(values)
    marks = ", ".join(f"${i}" for i in range(3, 3 + len(values)))
    world.sql(
        f"INSERT INTO metric_snapshots (social_account_id, captured_at, by_format, {names}) "  # noqa: S608
        f'VALUES ($1, now() - $2::interval, \'{{"REELS": {{"avg_views": 9}}}}\', {marks})',
        uuid.UUID(account),
        timedelta(days=days_ago),
        *values.values(),
    )
    world.sql(
        "UPDATE social_accounts SET last_synced_at = greatest(last_synced_at, now() - $2::interval), "
        "sync_priority = 0, next_sync_at = now() + interval '20 h' WHERE id = $1",
        uuid.UUID(account),
        timedelta(days=days_ago),
    )


def audience(world: World, account: str, dimension: str, days_ago: float, key: str) -> None:
    world.sql(
        "INSERT INTO audience_demographics (social_account_id, captured_at, audience, dimension, data) "
        "VALUES ($1, now() - $2::interval, 'followers', $3, $4)",
        uuid.UUID(account),
        timedelta(days=days_ago),
        dimension,
        json.dumps([{"key": key, "value": 3, "pct": 100.0}]),
    )


def test_a_new_account_says_that_numbers_are_on_their_way(world: World) -> None:
    account = joined(world)
    (shown,) = world.client.get(ACCOUNTS).json()["accounts"]
    assert (shown["id"], shown["platform"], shown["status"]) == (account, "instagram", "active")
    assert (shown["sync"]["state"], shown["numbers"]) == ("first_sync", None)
    assert shown["sync"]["last_synced_at"] is None


def test_the_list_shows_the_newest_numbers_of_each_account(world: World) -> None:
    first = joined(world)
    second = person(Platform.YOUTUBE)
    world.sign_in(second, Platform.YOUTUBE, mode="connect")
    synced(world, first, days_ago=2, followers=4000)
    synced(world, first, days_ago=0.1, followers=4500)
    answer = world.client.get(ACCOUNTS)
    assert answer.headers["cache-control"] == "no-store"
    instagram, youtube = answer.json()["accounts"]
    assert (instagram["numbers"]["followers"], instagram["numbers"]["er_by_followers"]) == (4500, 0.05)
    assert instagram["sync"]["state"] == "up_to_date"
    assert youtube["numbers"] is None
    assert "token" not in answer.text


@pytest.mark.parametrize(
    ("change", "state"),
    [
        ("status = 'needs_reconnect'", "needs_reconnect"),
        ("sync_lease_until = now() + interval '5 min'", "syncing"),
        ("sync_lease_until = now() - interval '5 min'", "up_to_date"),
        ("last_synced_at = now() - interval '2 days'", "delayed"),
        ("last_synced_at = NULL, sync_failures = 1", "delayed"),
    ],
)
def test_the_sync_state(world: World, change: str, state: str) -> None:
    account = joined(world)
    synced(world, account)
    world.sql(f"UPDATE social_accounts SET {change} WHERE id = $1", uuid.UUID(account))  # noqa: S608
    (shown,) = world.client.get(ACCOUNTS).json()["accounts"]
    assert shown["sync"]["state"] == state


def test_stats_have_the_latest_audience_of_each_kind(world: World) -> None:
    account = joined(world)
    synced(world, account)
    audience(world, account, "country", 3, "US")
    audience(world, account, "country", 1, "IN")
    audience(world, account, "gender", 5, "female")
    stats = world.client.get(f"{ACCOUNTS}/{account}/stats").json()
    assert stats["numbers"]["by_format"] == {"REELS": {"avg_views": 9}}
    assert {a["dimension"]: a["data"][0]["key"] for a in stats["audience"]} == {"country": "IN", "gender": "female"}


def test_history_has_one_point_per_indian_day_oldest_first(world: World) -> None:
    account = joined(world)
    for days, followers in ((400, 1), (100, 2), (3, 3), (1, 5)):
        synced(world, account, days_ago=days, followers=followers)
    synced(world, account, days_ago=1.0001, followers=4)  # moments earlier on the same day
    points = world.client.get(f"{ACCOUNTS}/{account}/history").json()["points"]
    assert [point["followers"] for point in points] == [3, 5]
    assert points[0]["day"] < points[1]["day"]
    points = world.client.get(f"{ACCOUNTS}/{account}/history", params={"days": 730}).json()["points"]
    assert [point["followers"] for point in points] == [1, 2, 3, 5]


@pytest.mark.parametrize("days", ["0", "731", "-1", "all"])
def test_history_refuses_silly_ranges(world: World, days: str) -> None:
    account = joined(world)
    assert world.client.get(f"{ACCOUNTS}/{account}/history", params={"days": days}).status_code == 422


def test_youtube_shows_only_its_own_numbers_without_the_extra_terms(world: World) -> None:
    """Also for rows stored while the setting was on."""
    account = joined(world, Platform.YOUTUBE)
    synced(world, account)
    stats = world.client.get(f"{ACCOUNTS}/{account}/stats").json()["numbers"]
    assert (stats["followers"], stats["avg_views"], stats["er_by_followers"], stats["by_format"]) == (
        5000,
        None,
        None,
        {},
    )
    (point,) = world.client.get(f"{ACCOUNTS}/{account}/history").json()["points"]
    assert (point["followers"], point["avg_views"], point["er_by_followers"]) == (5000, None, None)


def months(world: World, account: str, views: list[int]) -> None:
    """The last one is the running month."""
    for ago, count in enumerate(reversed(views)):
        world.sql(
            "INSERT INTO monthly_views (social_account_id, month, views) "
            "VALUES ($1, (date_trunc('month', now() AT TIME ZONE 'UTC') - make_interval(months => $2))::date, $3)",
            uuid.UUID(account),
            ago,
            count,
        )


def post(world: World, account: str, name: str, form: str, days_ago: int) -> None:
    world.sql(
        "INSERT INTO account_posts (social_account_id, post_id, published_at, format, views) "
        "VALUES ($1, $2, now() - make_interval(days => $3), $4, 10)",
        uuid.UUID(account),
        name,
        days_ago,
        form,
    )


def test_each_account_has_only_its_own_posts_and_views(world: World) -> None:
    instagram = joined(world)
    world.sign_in(person(Platform.YOUTUBE), Platform.YOUTUBE, mode="connect")
    youtube = next(a["id"] for a in world.client.get(ACCOUNTS).json()["accounts"] if a["platform"] == "youtube")
    post(world, instagram, "old-reel", "REELS", 9)
    post(world, instagram, "reel", "REELS", 2)
    post(world, youtube, "short", "shorts", 3)
    months(world, instagram, [7])
    months(world, youtube, [8])
    synced(world, youtube, lifetime_views=5_000_000_000)
    shown = {name: world.client.get(f"{ACCOUNTS}/{name}/stats").json() for name in (instagram, youtube)}
    assert [item["id"] for item in shown[instagram]["posts"]] == ["reel", "old-reel"]
    assert [item["id"] for item in shown[youtube]["posts"]] == ["short"]
    assert [item["views"] for item in shown[instagram]["views"]["months"]] == [7]
    assert [item["views"] for item in shown[youtube]["views"]["months"]] == [8]
    assert shown[instagram]["views"]["lifetime"] is None
    assert shown[youtube]["views"]["lifetime"] == 5_000_000_000


def test_estimates_follow_the_last_complete_month(world: World) -> None:
    account = joined(world, Platform.YOUTUBE)
    world.client.app.state.settings.yt_reporting_terms_accepted = True  # type: ignore[attr-defined]
    try:
        months(world, account, [1000 + 100 * n for n in range(12)])
        views = world.client.get(f"{ACCOUNTS}/{account}/stats").json()["views"]
    finally:
        world.client.app.state.settings.yt_reporting_terms_accepted = False  # type: ignore[attr-defined]
    complete = [item["month"] for item in views["months"] if item["complete"]]
    assert views["months"][-1]["complete"] is False
    assert len(views["estimates"]) == 2
    assert views["estimates"][0]["month"] > complete[-1]
    assert views["estimate_basis"] == "trend"


def test_no_estimates_from_gaps_or_without_youtubes_terms(world: World) -> None:
    account = joined(world)
    months(world, account, [1000 + 100 * n for n in range(12)])
    path = f"{ACCOUNTS}/{account}/stats"
    assert len(world.client.get(path).json()["views"]["estimates"]) == 2
    world.sql(
        "DELETE FROM monthly_views WHERE social_account_id = $1 AND month = "
        "(date_trunc('month', now() AT TIME ZONE 'UTC') - interval '5 months')::date",
        uuid.UUID(account),
    )
    assert world.client.get(path).json()["views"]["estimates"] == []
    other = new_browser(world)
    youtube = joined(other, Platform.YOUTUBE)
    months(world, youtube, [1000 + 100 * n for n in range(12)])
    views = other.client.get(f"{ACCOUNTS}/{youtube}/stats").json()["views"]  # the terms are off in the test settings
    assert (len(views["months"]), views["estimates"], views["estimate_basis"]) == (12, [], None)


# --- Other people's accounts --------------------------------------------------------------------------------------


def test_someone_elses_account_looks_like_none(world: World) -> None:
    theirs = joined(world)
    synced(world, theirs)
    thief = new_browser(world)
    joined(thief)
    before = world.sql("SELECT * FROM social_accounts WHERE id = $1", uuid.UUID(theirs))
    for account in (theirs, str(uuid.uuid4())):
        for answer in (
            thief.client.get(f"{ACCOUNTS}/{account}/stats"),
            thief.client.get(f"{ACCOUNTS}/{account}/history"),
            thief.post(f"/me/social-accounts/{account}/sync"),
        ):
            assert (answer.status_code, error_code(answer)) == (404, "not_found")
    assert world.sql("SELECT * FROM social_accounts WHERE id = $1", uuid.UUID(theirs)) == before


def test_disconnected_accounts_are_gone(world: World) -> None:
    account = joined(world)
    world.sql("UPDATE social_accounts SET status = 'revoked' WHERE id = $1", uuid.UUID(account))
    assert world.client.get(ACCOUNTS).json()["accounts"] == []
    assert world.client.get(f"{ACCOUNTS}/{account}/stats").status_code == 404


def test_everything_needs_a_session(world: World) -> None:
    account = joined(world)
    world.client.cookies.delete(SESSION_COOKIE)
    assert world.client.get(ACCOUNTS).status_code == 401
    assert world.client.get(f"{ACCOUNTS}/{account}/stats").status_code == 401
    assert world.post(f"/me/social-accounts/{account}/sync").status_code == 401


# --- "Update now" -------------------------------------------------------------------------------------------------


def row(world: World, account: str) -> Any:
    return world.sql("SELECT * FROM social_accounts WHERE id = $1", uuid.UUID(account))[0]


@pytest.mark.parametrize(("platform", "hours"), [(Platform.INSTAGRAM, 1), (Platform.YOUTUBE, 6)])
def test_update_now_works_once_per_cooldown(world: World, platform: Platform, hours: int) -> None:
    account = joined(world, platform)
    synced(world, account, days_ago=1)
    (shown,) = world.client.get(ACCOUNTS).json()["accounts"]
    assert datetime.fromisoformat(shown["sync"]["can_update_at"]) <= datetime.now(UTC)

    answer = world.post(f"/me/social-accounts/{account}/sync")
    assert (answer.status_code, answer.json()["state"]) == (202, "syncing")
    after = row(world, account)
    assert after["sync_priority"] == 1
    assert after["next_sync_at"] <= datetime.now(UTC)
    assert world.client.get(ACCOUNTS).json()["accounts"][0]["sync"]["state"] == "syncing"  # it is on its way

    assert world.post(f"/me/social-accounts/{account}/sync").status_code == 202  # pressed twice: no harm
    assert row(world, account) == after
    world.sql(
        "UPDATE social_accounts SET sync_priority = 0, next_sync_at = now() + interval '1 day', "
        "last_synced_at = now() WHERE id = $1",
        uuid.UUID(account),
    )  # done
    again = world.post(f"/me/social-accounts/{account}/sync")
    assert (again.status_code, error_code(again)) == (429, "rate_limited")
    assert hours * 3600 - 60 <= int(again.headers["Retry-After"]) <= hours * 3600


def test_update_now_right_after_a_sync_is_too_early(world: World) -> None:
    account = joined(world)
    synced(world, account)
    assert world.post(f"/me/social-accounts/{account}/sync").status_code == 429


def test_update_now_before_the_first_sync_changes_nothing(world: World) -> None:
    account = joined(world)
    before = row(world, account)
    assert world.post(f"/me/social-accounts/{account}/sync").status_code == 202
    assert row(world, account) == before


def test_update_now_needs_working_access(world: World) -> None:
    account = joined(world)
    world.sql("UPDATE social_accounts SET status = 'needs_reconnect' WHERE id = $1", uuid.UUID(account))
    answer = world.post(f"/me/social-accounts/{account}/sync")
    assert (answer.status_code, error_code(answer)) == (409, "needs_reconnect")


def test_update_now_needs_our_own_page(world: World) -> None:
    account = joined(world)
    assert world.client.post(f"{ACCOUNTS}/{account}/sync").status_code == 403


# --- Speed --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("path", "most"), [("", 1), ("/{id}/stats", 4), ("/{id}/history", 2)])
def test_few_statements_per_request(world: World, path: str, most: int) -> None:
    account = joined(world)
    synced(world, account)
    statements: list[str] = []
    engine = world.client.app.state.db.engine.sync_engine  # type: ignore[attr-defined]

    def record(_c: Any, _cur: Any, statement: str, *_: Any) -> None:
        statements.append(statement)

    event.listen(engine, "before_cursor_execute", record)
    try:
        assert world.client.get(ACCOUNTS + path.format(id=account)).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", record)
    queries = [s for s in statements if s.lstrip().upper().startswith("SELECT") and "FROM creators" not in s]
    assert 1 <= len(queries) <= most, statements
