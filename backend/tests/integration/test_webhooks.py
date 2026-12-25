"""Meta tells us that someone removed PeachClub, or wants their data deleted (docs/M6-DESIGN.md sections 4 and 5)."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time
import uuid
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest

from app.modules.social.providers.base import Account, Platform
from tests.site_support import World, error_code, new_browser, person

DEAUTHORIZE = "/api/v1/webhooks/meta/deauthorize"
DELETION = "/api/v1/webhooks/meta/data-deletion"
STATUS = "/api/v1/webhooks/meta/deletion-status"


def b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()


def signed(world: World, payload: Any, *, secret: str | None = None) -> str:
    key = secret or world.client.app.state.settings.ig_app_secret.get_secret_value()  # type: ignore[attr-defined]
    body = b64(json.dumps(payload).encode())
    return f"{b64(hmac.new(key.encode(), body.encode(), hashlib.sha256).digest())}.{body}"


def message(user_id: Any, *, age: float = 0, **other: Any) -> dict[str, Any]:
    return {"algorithm": "HMAC-SHA256", "issued_at": int(time.time() - age), "user_id": user_id} | other


def send(world: World, path: str, payload: Any, **options: Any) -> httpx.Response:
    return world.client.post(path, data={"signed_request": signed(world, payload, **options)})


def row(world: World, account: Account) -> Any:
    rows = world.sql("SELECT * FROM social_accounts WHERE platform_user_id = $1", account.id)
    return rows[0] if rows else None


def status(world: World, code: str) -> Any:
    return world.client.get(f"{STATUS}/{code}").json()


def expire(world: World, account: Account) -> None:
    """Six days later, the purge has run."""
    world.sql("UPDATE social_accounts SET delete_after = now() WHERE platform_user_id = $1", account.id)
    world.purge()


def test_removing_the_app_ends_access_but_not_the_way_to_log_in(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    answer = send(world, DEAUTHORIZE, message(asha.id))
    assert (answer.status_code, answer.json()) == (200, {})
    after = row(world, asha)
    assert (after["status"], after["access_token_enc"]) == ("needs_reconnect", None)
    assert after["delete_after"] is not None
    assert new_browser(world).sign_in(asha, mode="login") == "/welcome/"


def test_a_deletion_request_gets_a_code_and_a_page(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    answer = send(world, DELETION, message(asha.id)).json()
    code = answer["confirmation_code"]
    page = urlsplit(answer["url"])
    assert (page.path, parse_qs(page.query)) == ("/data-deletion.html", {"code": [code]})
    assert len(code) >= 22
    assert row(world, asha)["status"] == "revoked"
    shown = status(world, code)
    assert (shown["status"], shown["done_on"]) == ("received", None)
    assert asha.id not in json.dumps(shown)

    expire(world, asha)
    assert row(world, asha) is None  # and, as it was the only account, the creator too
    assert world.sql("SELECT 1 FROM creators WHERE handle = $1", f"h-{asha.username}") == []
    assert status(world, code)["status"] == "done"


def test_a_repeated_request_gets_the_same_code(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    request = message(asha.id)
    first, again = (send(world, DELETION, request).json() for _ in range(2))
    assert first == again
    later = send(world, DELETION, request | {"issued_at": request["issued_at"] + 1}).json()
    assert later["confirmation_code"] != first["confirmation_code"]


def test_an_old_copy_cannot_disconnect_someone_who_came_back(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    for path in (DEAUTHORIZE, DELETION):
        assert send(world, path, message(asha.id, age=120)).status_code == 200
        assert row(world, asha)["status"] == "active"
    send(world, DEAUTHORIZE, message(asha.id, age=30))  # their clock and ours may differ a little
    assert row(world, asha)["status"] == "needs_reconnect"


def test_deletion_after_removal_and_after_the_purge(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    send(world, DEAUTHORIZE, message(asha.id))
    planned = row(world, asha)["delete_after"]
    send(world, DELETION, message(asha.id))
    assert (row(world, asha)["status"], row(world, asha)["delete_after"]) == ("revoked", planned)  # not later

    bela = person()
    world.sign_up(bela)
    send(world, DEAUTHORIZE, message(bela.id))
    expire(world, bela)
    assert send(world, DEAUTHORIZE, message(bela.id, age=-5)).status_code == 200
    assert row(world, bela)["delete_after"] is None  # nothing left to erase
    code = send(world, DELETION, message(bela.id)).json()["confirmation_code"]
    assert row(world, bela)["status"] == "revoked"
    expire(world, bela)
    assert status(world, code)["status"] == "done"


def test_someone_we_dont_know_is_kept_for_us_to_look_at(world: World) -> None:
    stranger = str(uuid.uuid4().int)[:15]
    code = send(world, DELETION, message(stranger)).json()["confirmation_code"]
    assert status(world, code)["status"] == "received"
    (saved,) = world.sql("SELECT * FROM deletion_requests WHERE code = $1", code)
    assert (saved["person_id"], saved["social_account_id"]) == (stranger, None)


def test_only_instagram_accounts_are_metas(world: World) -> None:
    channel = person(Platform.YOUTUBE)
    world.sign_up(channel, platform=Platform.YOUTUBE)
    send(world, DELETION, message(channel.id))
    assert row(world, channel)["status"] == "active"


# --- Forged and broken requests -----------------------------------------------------------------------------------


def test_forged_requests_change_nothing(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    good = signed(world, message(asha.id))
    signature, body = good.split(".")
    other = b64(json.dumps(message(asha.id, extra=1)).encode())
    bad = [
        signed(world, message(asha.id), secret="wrong"),
        f"{signature}.{other}",
        f".{body}",
        body,
        f"{good}.x",
        "é.ü",
        "",
    ]
    for path in (DEAUTHORIZE, DELETION):
        for request in bad:
            answer = world.client.post(path, data={"signed_request": request})
            assert (answer.status_code, error_code(answer)) == (400, "invalid_signature"), request
        assert world.client.post(path).status_code == 400
        assert world.client.post(path, content=b"\xff\xfe=1").status_code == 400
    assert row(world, asha)["status"] == "active"


@pytest.mark.parametrize(
    "change",
    [
        {"algorithm": "none"},
        {"algorithm": None},
        {"user_id": None},
        {"user_id": ""},
        {"user_id": {"a": 1}},
        {"user_id": "1" * 200},
        {"issued_at": None},
        {"issued_at": "soon"},
        {"issued_at": True},
        {"issued_at": 10**30},
        {"issued_at": -1},
    ],
)
def test_signed_nonsense_is_refused(world: World, change: dict[str, Any]) -> None:
    assert send(world, DELETION, message("123") | change).status_code == 400


def test_a_signed_list_is_refused(world: World) -> None:
    assert send(world, DELETION, [1]).status_code == 400


def test_huge_requests_are_refused_unread(world: World) -> None:
    answer = world.client.post(DELETION, data={"signed_request": "a" * 9000})
    assert answer.status_code == 413


def test_guessing_signatures_is_limited_but_real_ones_still_pass(world: World) -> None:
    answers = [world.client.post(DEAUTHORIZE, data={"signed_request": "a.b"}).status_code for _ in range(31)]
    assert answers[-1] == 429
    asha = person()
    world.sign_up(asha)
    assert send(world, DEAUTHORIZE, message(asha.id)).status_code == 200


def test_numbers_as_ids_work_too(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    number = uuid.uuid4().int >> 70
    world.sql("UPDATE social_accounts SET platform_user_id = $1 WHERE platform_user_id = $2", str(number), asha.id)
    send(world, DEAUTHORIZE, message(number))
    (saved,) = world.sql("SELECT status FROM social_accounts WHERE platform_user_id = $1", str(number))
    assert saved["status"] == "needs_reconnect"


@pytest.mark.parametrize("code", ["unknown", "x" * 90])
def test_unknown_codes(world: World, code: str) -> None:
    assert world.client.get(f"{STATUS}/{code}").status_code == 404


def test_the_status_page_is_rate_limited(world: World) -> None:
    assert [world.client.get(f"{STATUS}/x").status_code for _ in range(31)][-1] == 429
