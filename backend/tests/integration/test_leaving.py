"""Disconnecting an account and deleting the creator account, over HTTP (docs/M6-DESIGN.md section 5)."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import pytest
from redis.exceptions import ConnectionError as RedisConnectionError

from app.core.cookies import SESSION_COOKIE
from app.modules.social.providers.base import Account, Platform
from tests.site_support import CSRF, World, code_for, error_code, new_browser, person

IG, YT = Platform.INSTAGRAM, Platform.YOUTUBE


def account_row(world: World, account: Account) -> Any:
    rows = world.sql("SELECT * FROM social_accounts WHERE platform_user_id = $1", account.id)
    return rows[0] if rows else None


def with_two_accounts(world: World) -> tuple[Account, Account]:
    first, second = person(IG), person(YT)
    world.sign_up(first)
    assert world.sign_in(second, YT, mode="connect") == "/welcome/?connected=youtube"
    return first, second


def disconnect(world: World, account: Account, code: str | None = None) -> Any:
    path = f"/me/social-accounts/{account_row(world, account)['id']}/disconnect"
    return world.post(path, {"code": code} if code else {})


# --- Disconnecting ------------------------------------------------------------------------------------------------


def test_disconnecting_erases_tokens_at_once_and_tells_google(world: World) -> None:
    _, channel = with_two_accounts(world)
    answer = disconnect(world, channel)
    assert (answer.status_code, answer.json()) == (200, {"access_left": []})
    row = account_row(world, channel)
    assert (row["status"], row["access_token_enc"], row["refresh_token_enc"]) == ("revoked", None, None)
    assert timedelta(days=5.9) < row["delete_after"] - datetime.now(UTC) <= timedelta(days=6)
    assert row["sync_attempt_id"] is None
    assert world.youtube.revoked == ["yt-refresh"]
    assert [a["platform"] for a in world.me().json()["accounts"]] == ["instagram"]
    assert new_browser(world).sign_in(channel, YT, mode="login") == "/login/?error=no_account"


def test_our_copy_goes_even_if_google_does_not_answer(world: World) -> None:
    _, channel = with_two_accounts(world)
    world.youtube.revoke_works = False
    assert disconnect(world, channel).json() == {"access_left": ["youtube"]}
    assert account_row(world, channel)["refresh_token_enc"] is None


def test_the_last_account_stays(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    answer = disconnect(world, asha)
    assert (answer.status_code, error_code(answer)) == (409, "last_account")
    assert account_row(world, asha)["status"] == "active"


def test_two_disconnects_at_once_leave_one_account(world: World) -> None:
    for _ in range(5):
        browser = new_browser(world)
        pair = with_two_accounts(browser)
        paths = [f"/me/social-accounts/{account_row(world, account)['id']}/disconnect" for account in pair]
        with ThreadPoolExecutor(2) as threads:
            answers = list(threads.map(browser.post, paths))
        assert sorted(answer.status_code for answer in answers) == [200, 409]


def test_disconnecting_needs_a_recent_log_in(world: World) -> None:
    _, channel = with_two_accounts(world)
    world.age_session(minutes=16)
    answer = disconnect(world, channel)
    assert (answer.status_code, error_code(answer)) == (403, "login_again")
    assert account_row(world, channel)["status"] == "active"


def test_disconnecting_needs_the_second_factor(world: World) -> None:
    first, channel = with_two_accounts(world)
    secret, _ = world.turn_on_2fa()
    world.allow_next_code(first)
    missing, wrong = disconnect(world, channel), disconnect(world, channel, "000000")
    assert (error_code(missing), error_code(wrong)) == ("invalid_code", "invalid_code")
    assert account_row(world, channel)["status"] == "active"
    assert disconnect(world, channel, code_for(secret)).status_code == 200


def test_a_code_is_not_wasted_on_the_last_account(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    _, recovery = world.turn_on_2fa()
    assert error_code(disconnect(world, asha, recovery[0])) == "last_account"
    assert world.me().json()["two_factor"]["recovery_codes_left"] == 10


def test_nobody_disconnects_someone_elses_account(world: World) -> None:
    theirs = with_two_accounts(world)
    thief = new_browser(world)
    with_two_accounts(thief)
    for account in theirs:
        answer = disconnect(thief, account)
        assert (answer.status_code, error_code(answer)) == (404, "not_found")
        assert account_row(world, account)["status"] == "active"


def test_other_sites_cannot_disconnect_or_delete(world: World) -> None:
    asha, channel = with_two_accounts(world)
    path = f"/api/v1/me/social-accounts/{account_row(world, channel)['id']}/disconnect"
    evil = CSRF | {"Origin": "https://evil.example"}
    assert world.client.post(path, json={}, headers=evil).status_code == 403
    body = {"handle": f"h-{asha.username}"}
    assert world.client.post("/api/v1/me/delete", json=body, headers=evil).status_code == 403


# --- Deleting the creator account ---------------------------------------------------------------------------------


def test_deleting_everything(world: World) -> None:
    asha, channel = with_two_accounts(world)
    other_device = new_browser(world)
    other_device.sign_in(asha, mode="login")
    answer = world.post("/me/delete", {"handle": f"H-{asha.username}"})
    assert (answer.status_code, answer.json()) == (200, {"access_left": []})
    assert SESSION_COOKIE not in world.client.cookies
    assert other_device.me().status_code == 401
    (creator,) = world.sql("SELECT * FROM creators WHERE handle = $1", f"h-{asha.username}")
    assert creator["status"] == "deleted"
    assert timedelta(days=5.9) < creator["delete_after"] - datetime.now(UTC) <= timedelta(days=6)
    for account in (asha, channel):
        row = account_row(world, account)
        assert (row["status"], row["access_token_enc"], row["refresh_token_enc"]) == ("revoked", None, None)
    assert world.youtube.revoked == ["yt-refresh"]
    for mode in ("login", "signup"):
        query = {"handle": "brand-new", "lanes": "food", "accept_terms": "1"} if mode == "signup" else {}
        assert "error=account_deleted" in new_browser(world).sign_in(asha, mode=mode, **query)


def test_we_can_undo_a_deletion_with_the_readmes_sql(world: World) -> None:
    asha, channel = with_two_accounts(world)
    older = person(YT)
    world.sign_in(older, YT, mode="connect")
    assert disconnect(world, older).status_code == 200
    world.post("/me/delete", {"handle": f"h-{asha.username}"})
    readme = (Path(__file__).parents[2] / "README.md").read_text()
    sql = readme.split("wants it back**")[1].split("```sql")[1].split("```")[0]
    world.script(sql.replace("their-handle", f"h-{asha.username}"))
    assert [account_row(world, a)["status"] for a in (asha, channel, older)] == [
        "needs_reconnect",
        "needs_reconnect",
        "revoked",
    ]
    assert new_browser(world).sign_in(asha, mode="login") == "/welcome/"
    assert account_row(world, asha)["delete_after"] is None


@pytest.mark.parametrize("handle", ["", "someone-else"])
def test_deleting_needs_the_typed_handle(world: World, handle: str) -> None:
    asha = person()
    world.sign_up(asha)
    answer = world.post("/me/delete", {"handle": handle})
    assert (answer.status_code, error_code(answer)) == (400, "invalid_handle")
    assert world.me().status_code == 200


def test_deleting_needs_a_recent_log_in_and_the_second_factor(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    body = {"handle": f"h-{asha.username}"}
    secret, _ = world.turn_on_2fa()
    world.allow_next_code(asha)
    assert error_code(world.post("/me/delete", body)) == "invalid_code"
    world.age_session(minutes=16)
    assert error_code(world.post("/me/delete", body | {"code": code_for(secret)})) == "login_again"
    world.age_session(minutes=1)
    assert world.post("/me/delete", body | {"code": code_for(secret)}).status_code == 200


def test_a_session_that_survives_an_outage_is_still_useless(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    asha = person()
    world.sign_up(asha)
    other_device = new_browser(world)
    other_device.sign_in(asha, mode="login")

    async def down(_: uuid.UUID) -> int:
        raise RedisConnectionError("down")

    monkeypatch.setattr(world.client.app.state.sessions, "delete_all_for_creator", down)  # type: ignore[attr-defined]
    assert world.post("/me/delete", {"handle": f"h-{asha.username}"}).status_code == 200
    assert other_device.me().status_code == 403
