"""Signing up, logging in, connecting and 2FA, end to end over HTTP against real Postgres and Redis.

Google and Meta are replaced by :class:`FakeProvider`: "signing in" there means setting ``provider.accounts``.
Every test uses its own account ids and handles, because the database is shared by the whole run.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import MagicMock
from urllib.parse import parse_qs, urlsplit

import asyncpg
import httpx
import pytest
from fastapi.testclient import TestClient
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from app.core import totp
from app.core.cookies import OAUTH_COOKIE, PENDING_COOKIE, SESSION_COOKIE
from app.core.flags import FeatureFlags
from app.core.security import hash_session_token, pkce_challenge
from app.main import create_app
from app.modules.auth import oauth
from app.modules.social.providers.base import (
    Account,
    ErrorKind,
    Platform,
    Profile,
    ProviderError,
    SocialProvider,
    TokenSet,
)
from tests.conftest import make_settings
from tests.db import DatabaseUrls

SITE = "http://localhost:5173"
OURS = {"sec-fetch-site": "same-site", "referer": SITE + "/"}  # what browsers send from our pages
CSRF = {"X-PeachClub-Client": "web", "Origin": SITE}
KEY = "dGVzdC1rZXktdGVzdC1rZXktdGVzdC1rZXktdGVzdC0="  # 32 bytes, test only


@dataclass
class FakeProvider:
    platform: Platform
    accounts: list[Account] = field(default_factory=list)
    tokens: TokenSet = field(default_factory=lambda: TokenSet("access-1", expires_at=None))
    error: ProviderError | None = None
    delay: float = 0
    issues_refresh_tokens: bool = False
    required_scopes: tuple[str, ...] = ("read",)
    verifiers: list[str | None] = field(default_factory=list)

    def authorize_url(self, state: str, *, challenge: str | None = None, consent: bool = True) -> str:
        return f"https://platform.example/auth?state={state}&challenge={challenge}&consent={int(consent)}"

    async def exchange_code(self, code: str, *, verifier: str | None = None) -> TokenSet:
        self.verifiers.append(verifier)
        await asyncio.sleep(self.delay)
        if self.error:
            raise self.error
        return self.tokens

    async def list_accounts(self, access_token: str) -> list[Account]:
        return self.accounts

    async def fetch_profile(self, access_token: str, account_id: str) -> Profile:
        return next(a.profile for a in PEOPLE[self.platform] if a.id == account_id and a.profile)


PEOPLE: dict[Platform, list[Account]] = {Platform.INSTAGRAM: [], Platform.YOUTUBE: []}


def person(platform: Platform = Platform.INSTAGRAM, followers: int | None = 5000) -> Account:
    """A new account on the platform. Instagram's list has no profiles, as in reality."""
    name = uuid.uuid4().hex[:12]
    profile = Profile(
        platform_user_id=f"id-{name}", username=name, display_name="Asha", avatar_url=None, followers=followers
    )
    PEOPLE[platform].append(Account(f"id-{name}", name, profile))
    return Account(f"id-{name}", name, profile if platform is Platform.YOUTUBE else None)


@dataclass
class World:
    """One browser on our site."""

    client: TestClient
    instagram: FakeProvider
    youtube: FakeProvider
    redis_url: str
    dsn: str

    def start(self, platform: str = "instagram", headers: dict[str, str] | None = None, **query: str) -> httpx.Response:
        return self.client.get(
            f"/api/v1/auth/{platform}/start", params=query, headers=OURS if headers is None else headers
        )

    def back(self, started: httpx.Response, platform: str = "instagram", **query: str) -> httpx.Response:
        state = parse_qs(urlsplit(started.headers["location"]).query)["state"][0]
        params = {"state": state, "code": "code-1"} | query
        return self.client.get(
            f"/api/v1/auth/{platform}/callback", params=params, headers={"sec-fetch-site": "cross-site"}
        )

    def sign_in(self, account: Account, platform: Platform = Platform.INSTAGRAM, **query: str) -> str:
        """Go through the platform as this account. Returns the page of our site it ends on."""
        provider = self.instagram if platform is Platform.INSTAGRAM else self.youtube
        provider.accounts = [account]
        return page(self.back(self.start(platform.value, **query), platform.value))

    def sign_up(self, account: Account, handle: str | None = None, platform: Platform = Platform.INSTAGRAM) -> str:
        handle = handle or f"h-{account.username}"
        return self.sign_in(account, platform, mode="signup", handle=handle, lanes="food,tech", accept_terms="1")

    def post(self, path: str, body: dict[str, Any] | None = None) -> httpx.Response:
        return self.client.post(f"/api/v1{path}", json=body or {}, headers=CSRF)

    def me(self) -> httpx.Response:
        return self.client.get("/api/v1/me")

    def sql(self, query: str, *args: Any) -> list[asyncpg.Record]:
        async def run() -> list[asyncpg.Record]:
            connection = await asyncpg.connect(self.dsn)
            try:
                return await connection.fetch(query, *args)
            finally:
                await connection.close()

        return asyncio.run(run())

    def redis(self, *command: Any) -> Any:
        async def run() -> Any:
            async with Redis.from_url(self.redis_url, decode_responses=True) as redis:
                return await redis.execute_command(*command)

        return asyncio.run(run())

    def age_session(self, **age: float) -> None:
        key = f"pc:sess:{hash_session_token(self.client.cookies[SESSION_COOKIE])}"
        data = json.loads(self.redis("GET", key))
        data["created_at"] = (datetime.now(UTC) - timedelta(**age)).isoformat()
        self.redis("SET", key, json.dumps(data), "EX", 3600)

    def turn_on_2fa(self) -> tuple[str, list[str]]:
        secret = self.post("/me/two-factor/setup").json()["secret"]
        answer = self.post("/me/two-factor/confirm", {"code": code_for(secret)})
        assert answer.status_code == 200, answer.text
        return secret, answer.json()["recovery_codes"]

    def allow_next_code(self, account: Account) -> None:
        """As if 90 seconds had passed since the last code."""
        self.sql(
            "UPDATE creator_two_factor SET last_used_step = last_used_step - 3 WHERE creator_id = "
            "(SELECT creator_id FROM social_accounts WHERE platform_user_id = $1)",
            account.id,
        )


def code_for(secret: str) -> str:
    return totp._code_at(__import__("base64").b32decode(secret), int(time.time()) // 30)


def page(response: httpx.Response) -> str:
    assert response.status_code == 302, response.text
    location = response.headers["location"]
    assert location.startswith(SITE + "/"), location
    return location.removeprefix(SITE)


def error_code(response: httpx.Response) -> str:
    return response.json()["error"]["code"]


class Flags:
    def __init__(self) -> None:
        self.now = FeatureFlags(signups_enabled=True, instagram_enabled=True, youtube_enabled=True, sync_enabled=True)

    async def get(self) -> FeatureFlags:
        return self.now


@pytest.fixture
def world(test_database: DatabaseUrls, clean_redis: tuple[str, Redis]) -> Iterator[World]:
    dsn = DatabaseUrls.asyncpg_dsn(test_database.app)
    settings = make_settings(
        database_url=dsn,
        redis_url=clean_redis[0],
        frontend_url=SITE,
        token_enc_keys=json.dumps({"k1": KEY}),
        token_enc_active_key_id="k1",
    )
    app = create_app(settings)
    app.state.flags = Flags()
    with TestClient(app, follow_redirects=False) as client:
        instagram = FakeProvider(Platform.INSTAGRAM, tokens=TokenSet("ig-token", expires_at=None))
        youtube = FakeProvider(
            Platform.YOUTUBE,
            tokens=TokenSet("yt-token", expires_at=datetime.now(UTC), refresh_token="yt-refresh", scopes=("read",)),
            issues_refresh_tokens=True,
        )
        providers: dict[Platform, SocialProvider] = {Platform.INSTAGRAM: instagram, Platform.YOUTUBE: youtube}
        app.state.providers = providers
        yield World(client, instagram, youtube, clean_redis[0], dsn)


def new_browser(world: World) -> World:
    client = TestClient(world.client.app, follow_redirects=False)
    client.portal = world.client.portal  # same event loop: the app's connections belong to it
    return replace(world, client=client)


# --- Sign-up ---


@pytest.mark.parametrize("platform", list(Platform))
def test_sign_up_creates_everything_and_logs_in(world: World, platform: Platform) -> None:
    asha = person(platform)
    assert world.sign_up(asha, f"H-{asha.username}", platform) == "/welcome/?new=1"
    me = world.me().json()
    assert (me["handle"], me["lanes"]) == (f"h-{asha.username}", ["food", "tech"])
    assert [(a["platform"], a["username"], a["status"]) for a in me["accounts"]] == [
        (platform, asha.username, "active")
    ]
    assert me["two_factor"] == {"enabled": False, "recovery_codes_left": 0}
    assert OAUTH_COOKIE not in world.client.cookies

    (row,) = world.sql(
        "SELECT c.*, s.access_token_enc, s.refresh_token_enc, s.next_sync_at FROM creators c "
        "JOIN social_accounts s ON s.creator_id = c.id WHERE s.platform_user_id = $1",
        asha.id,
    )
    assert row["terms_version"] == "2026-12-24"
    assert row["terms_accepted_at"] is not None
    assert row["next_sync_at"] <= datetime.now(UTC)
    assert "token" not in row["access_token_enc"]  # encrypted
    assert (row["refresh_token_enc"] is not None) is (platform is Platform.YOUTUBE)


@pytest.mark.parametrize(
    ("change", "code"),
    [
        ({"handle": "-bad-"}, "invalid_handle"),
        ({"handle": "admin"}, "handle_reserved"),
        ({"lanes": ""}, "invalid_lanes"),
        ({"lanes": "food,tech,travel,comedy"}, "invalid_lanes"),
        ({"lanes": "food,food"}, "invalid_lanes"),
        ({"lanes": "gambling"}, "invalid_lanes"),
        ({"accept_terms": ""}, "terms_required"),
        ({"accept_terms": "true"}, "terms_required"),
        ({"mode": "admin"}, "validation_error"),
    ],
)
def test_sign_up_is_checked_before_leaving_our_site(world: World, change: dict[str, str], code: str) -> None:
    query = {"mode": "signup", "handle": "fine-handle", "lanes": "food", "accept_terms": "1"} | change
    location = page(world.start(**query))
    assert parse_qs(urlsplit(location).query)["error"] == [code]
    assert urlsplit(location).path == "/login/"


def test_a_taken_handle_is_refused_at_once(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    taken = {"mode": "signup", "handle": f"H-{asha.username}", "lanes": "food", "accept_terms": "1"}
    assert page(world.start(**taken)) == "/login/?error=handle_taken&mode=signup"


@pytest.mark.parametrize(
    ("platform", "followers", "code"),
    [
        (Platform.INSTAGRAM, 999, "below_ig_threshold"),
        (Platform.INSTAGRAM, None, "connect_failed"),
        (Platform.YOUTUBE, 1999, "below_yt_threshold"),
        (Platform.YOUTUBE, None, "yt_subscribers_hidden"),
    ],
)
def test_ineligible_accounts_leave_nothing_behind(
    world: World, platform: Platform, followers: int | None, code: str
) -> None:
    small = person(platform, followers)
    assert world.sign_up(small, platform=platform) == f"/login/?error={code}&mode=signup"
    assert SESSION_COOKIE not in world.client.cookies
    assert not world.sql("SELECT 1 FROM creators WHERE handle = $1", f"h-{small.username}")


def test_a_small_creator_who_already_joined_can_still_log_in(world: World) -> None:
    asha = person(Platform.YOUTUBE)
    world.sign_up(asha, platform=Platform.YOUTUBE)
    assert asha.profile
    shrunk = replace(asha, profile=replace(asha.profile, followers=3))
    assert world.sign_in(shrunk, Platform.YOUTUBE, mode="login") == "/welcome/"


def test_signing_up_twice_logs_in(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    assert new_browser(world).sign_up(asha, "another-handle") == "/welcome/?notice=already_member"
    assert not world.sql("SELECT 1 FROM creators WHERE handle = 'another-handle'")


def test_two_people_racing_for_a_handle(world: World) -> None:
    first, second, handle = person(), person(), f"race-{uuid.uuid4().hex[:8]}"
    query = {"mode": "signup", "handle": handle, "lanes": "food", "accept_terms": "1"}
    other = new_browser(world)
    started = [world.start(**query), other.start(**query)]  # both see it free
    world.instagram.accounts = [first]
    assert page(world.back(started[0])) == "/welcome/?new=1"
    world.instagram.accounts = [second]
    assert page(other.back(started[1])) == "/login/?error=handle_taken&mode=signup"
    assert not world.sql("SELECT 1 FROM social_accounts WHERE platform_user_id = $1", second.id)


# --- Logging in ---


def test_login_replaces_the_session_and_the_tokens(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    old = world.client.cookies[SESSION_COOKIE]
    before = world.sql("SELECT access_token_enc FROM social_accounts WHERE platform_user_id = $1", asha.id)
    assert world.sign_in(asha, mode="login") == "/welcome/"
    assert world.client.cookies[SESSION_COOKIE] != old
    assert world.me().status_code == 200
    assert world.redis("EXISTS", f"pc:sess:{hash_session_token(old)}") == 0
    assert world.sql("SELECT access_token_enc FROM social_accounts WHERE platform_user_id = $1", asha.id) != before


def test_unknown_accounts_cannot_log_in(world: World) -> None:
    assert world.sign_in(person(), mode="login") == "/login/?error=no_account"


def test_a_suspended_creator_cannot_log_in(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    world.sql("UPDATE creators SET status = 'suspended' WHERE handle = $1", f"h-{asha.username}")
    assert new_browser(world).sign_in(asha, mode="login") == "/login/?error=account_inactive"


def test_a_disconnected_account_is_not_a_way_in(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    world.sql("UPDATE social_accounts SET status = 'revoked' WHERE platform_user_id = $1", asha.id)
    thief = new_browser(world)
    assert thief.sign_in(asha, mode="login") == "/login/?error=no_account"
    assert thief.sign_up(asha, "new-handle-x") == "/login/?error=account_linked_elsewhere&mode=signup"
    assert SESSION_COOKIE not in thief.client.cookies


def test_returning_youtube_creators_skip_googles_permission_page(world: World) -> None:
    asha = person(Platform.YOUTUBE)
    world.sign_up(asha, platform=Platform.YOUTUBE)
    enc = world.sql("SELECT refresh_token_enc FROM social_accounts WHERE platform_user_id = $1", asha.id)
    assert "consent=0" in world.start("youtube", mode="login").headers["location"]
    world.youtube.tokens = replace(world.youtube.tokens, refresh_token=None)
    assert world.sign_in(asha, Platform.YOUTUBE, mode="login") == "/welcome/"
    assert world.sql("SELECT refresh_token_enc FROM social_accounts WHERE platform_user_id = $1", asha.id) == enc

    # The stored token stopped working: Google has to ask once more, and only once.
    world.sql("UPDATE social_accounts SET status = 'needs_reconnect' WHERE platform_user_id = $1", asha.id)
    world.youtube.accounts = [asha]
    again = world.back(world.start("youtube", mode="login"), "youtube")
    assert "consent=1" in again.headers["location"]
    assert page(world.back(again, "youtube")) == "/login/?error=connect_failed"
    again = world.back(world.start("youtube", mode="login"), "youtube")
    world.youtube.tokens = replace(world.youtube.tokens, refresh_token="fresh")
    assert page(world.back(again, "youtube")) == "/welcome/"
    assert world.me().json()["accounts"][0]["status"] == "active"


# --- The way back from the platform ---


def test_pkce_ties_the_code_to_this_sign_in(world: World) -> None:
    world.instagram.accounts = [person()]
    started = world.start(mode="login")
    world.back(started)
    (verifier,) = world.instagram.verifiers
    assert verifier
    assert pkce_challenge(verifier) == parse_qs(urlsplit(started.headers["location"]).query)["challenge"][0]


def test_a_callback_needs_the_browser_that_started_it_and_works_once(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    started = world.start(mode="login")
    victim = new_browser(world)
    assert page(victim.back(started)) == "/login/?error=session_expired"  # no cookie: login CSRF
    assert page(world.back(started, state="other")) == "/login/?error=state_mismatch"
    assert page(world.back(started)) == "/login/?error=session_expired"  # the cookie is gone after one try


def test_a_state_for_one_platform_does_not_work_on_another(world: World) -> None:
    started = world.start("instagram", mode="login")
    assert page(world.back(started, "youtube")) == "/login/?error=state_mismatch"


@pytest.mark.parametrize(
    ("query", "code"),
    [
        ({"error": "access_denied"}, "access_denied"),
        ({"error": "<script>"}, "connect_failed"),
        ({"code": ""}, "connect_failed"),
    ],
)
def test_the_platform_said_no(world: World, query: dict[str, str], code: str) -> None:
    assert page(world.back(world.start(mode="login"), **query)) == f"/login/?error={code}"
    assert not world.instagram.verifiers  # nothing was exchanged


@pytest.mark.parametrize(
    ("kind", "code"),
    [
        (ErrorKind.NO_ACCOUNT, "no_instagram_account"),
        (ErrorKind.UNAVAILABLE, "platform_unavailable"),
        (ErrorKind.RATE_LIMITED, "platform_unavailable"),
        (ErrorKind.MISCONFIGURED, "platform_unavailable"),
        (ErrorKind.AUTH, "connect_failed"),
        (ErrorKind.BAD_RESPONSE, "connect_failed"),
    ],
)
def test_platform_errors(world: World, kind: ErrorKind, code: str) -> None:
    world.instagram.error = ProviderError(Platform.INSTAGRAM, kind)
    assert world.sign_in(person(), mode="login") == f"/login/?error={code}"


def test_no_channel_and_missing_permissions(world: World) -> None:
    world.youtube.error = ProviderError(Platform.YOUTUBE, ErrorKind.NO_ACCOUNT)
    assert world.sign_in(person(Platform.YOUTUBE), Platform.YOUTUBE) == "/login/?error=no_youtube_channel"
    world.youtube.error = None
    world.youtube.tokens = replace(world.youtube.tokens, scopes=("email",))
    assert world.sign_in(person(Platform.YOUTUBE), Platform.YOUTUBE) == "/login/?error=missing_permissions"


def test_a_platform_that_hangs_is_given_up_on(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(oauth, "PLATFORM_BUDGET_SECONDS", 0.05)
    world.instagram.delay = 5
    before = time.monotonic()
    assert world.sign_in(person(), mode="login") == "/login/?error=platform_unavailable"
    assert time.monotonic() - before < 2


def test_kill_switches_apply_on_the_way_out_and_back(world: World) -> None:
    flags = world.client.app.state.flags  # type: ignore[attr-defined]
    asha = person()
    world.instagram.accounts = [asha]
    signup = {"mode": "signup", "handle": f"h-{asha.username}", "lanes": "food", "accept_terms": "1"}
    started = world.start(**signup)
    flags.now = replace(flags.now, signups_enabled=False)
    assert page(world.back(started)) == "/login/?error=signups_paused&mode=signup"
    assert page(world.start(**signup)) == "/login/?error=signups_paused&mode=signup"
    started = world.start(mode="login")
    flags.now = replace(flags.now, instagram_enabled=False)
    assert page(world.back(started)) == "/login/?error=platform_unavailable"
    assert page(world.start(mode="login")) == "/login/?error=platform_unavailable"
    assert "platform.example" in world.start("youtube", mode="login").headers["location"]


@pytest.mark.parametrize(
    ("headers", "allowed"),
    [
        ({"sec-fetch-site": "same-site", "referer": SITE + "/"}, True),
        ({"sec-fetch-site": "same-site", "referer": "http://blog.localhost:5173/"}, False),  # a hacked subdomain
        ({"sec-fetch-site": "same-site"}, False),  # which can also hide where it is
        ({"sec-fetch-site": "same-origin"}, True),
        ({"sec-fetch-site": "cross-site", "referer": SITE + "/login/"}, False),
        ({"sec-fetch-site": "none"}, False),
        ({"referer": SITE + "/login/"}, True),  # an old browser
        ({"referer": "https://evil.example/"}, False),
        ({"referer": SITE + ".evil.example/"}, False),
        ({}, False),
    ],
)
def test_other_sites_cannot_start_a_sign_up(world: World, headers: dict[str, str], allowed: bool) -> None:
    query = {"mode": "signup", "handle": "their-choice", "lanes": "food", "accept_terms": "1"}
    location = world.start(headers=headers, **query).headers["location"]
    assert location.startswith("https://platform.example") is allowed
    if not allowed:
        assert "error=forbidden" in location


def test_unknown_platforms_are_404(world: World) -> None:
    assert world.start("tiktok").status_code == 404
    assert world.client.get("/api/v1/auth/tiktok/callback").status_code == 404


def test_too_many_tries(world: World) -> None:
    # One address can be a whole mobile network, or everyone at an event, so this is not a limit per person.
    pages = [world.start(mode="login").headers["location"] for _ in range(101)]
    assert all("platform.example" in location for location in pages[:100])
    assert pages[100] == f"{SITE}/login/?error=rate_limited"


def test_one_waiting_sign_in_cannot_use_up_the_tries_of_others_on_the_same_network(world: World) -> None:
    world.instagram.accounts = [person(), person()]
    query = {"mode": "signup", "handle": "same-network", "lanes": "food", "accept_terms": "1"}
    neighbour = new_browser(world)
    for browser in (world, neighbour):
        assert page(browser.back(browser.start(**query))) == "/login/?step=account"
    answers = [world.client.get("/api/v1/auth/pending").status_code for _ in range(31)]
    assert answers == [200] * 30 + [429]
    assert neighbour.client.get("/api/v1/auth/pending").status_code == 200


@pytest.mark.parametrize(
    ("query", "expected"),
    [
        ({"mode": "connect"}, "/welcome/?error=state_mismatch"),
        (
            {"mode": "signup", "handle": "keep-my-form", "lanes": "food", "accept_terms": "1"},
            "/login/?error=state_mismatch&mode=signup",
        ),
        ({"mode": "login"}, "/login/?error=state_mismatch"),
    ],
)
def test_a_failed_return_goes_back_to_where_the_creator_was(world: World, query: dict[str, str], expected: str) -> None:
    world.sign_up(person())
    started = world.start(**query)
    assert page(world.back(started, state="other")) == expected


def test_a_tampered_cookie_does_not_choose_the_page(world: World) -> None:
    world.sign_up(person())
    started = world.start(mode="connect")
    signed = world.client.cookies[OAUTH_COOKIE]
    world.client.cookies.clear()
    world.client.cookies.set(OAUTH_COOKIE, signed[:-4] + "AAAA")
    assert page(world.back(started)) == "/login/?error=state_mismatch"


def test_redis_down_on_the_way_back_keeps_a_connecting_creator_on_their_page(
    world: World, monkeypatch: pytest.MonkeyPatch
) -> None:
    async def down(*_: object) -> None:
        raise RedisConnectionError("down")

    world.sign_up(person())
    started = world.start(mode="connect")
    monkeypatch.setattr(world.client.app.state.sessions, "get", down)  # type: ignore[attr-defined]
    assert page(world.back(started)) == "/welcome/?error=service_unavailable"


def test_redis_down_is_a_friendly_page(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    async def down(*_: object, **__: object) -> None:
        raise RedisConnectionError("down")

    asha = person()
    world.sign_up(asha)
    monkeypatch.setattr(world.client.app.state.sessions, "create", down)  # type: ignore[attr-defined]
    assert new_browser(world).sign_in(asha, mode="login") == "/login/?error=service_unavailable"


def test_redis_down_is_a_503_for_the_second_step(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    async def down(*_: object, **__: object) -> None:
        raise RedisConnectionError("down")

    world.instagram.accounts = [person(), person()]
    query = {"mode": "signup", "handle": "redis-down", "lanes": "food", "accept_terms": "1"}
    world.back(world.start(**query))
    monkeypatch.setattr("app.core.sealed_store.SealedStore.get", down)
    answer = world.client.get("/api/v1/auth/pending")
    assert (answer.status_code, error_code(answer)) == (503, "service_unavailable")


def test_a_refused_sign_in_is_logged_with_its_reason(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    log = MagicMock()
    monkeypatch.setattr(oauth, "log", log)
    world.youtube.error = ProviderError(Platform.YOUTUBE, ErrorKind.NO_ACCOUNT)
    world.sign_in(person(Platform.YOUTUBE), Platform.YOUTUBE)
    log.info.assert_called_once_with("oauth_refused", platform="youtube", mode="login", code="no_youtube_channel")


def test_our_own_bugs_are_a_friendly_page_too(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    async def broken(*_: object, **__: object) -> None:
        raise RuntimeError("bug")

    monkeypatch.setattr(oauth, "begin", broken)
    assert page(world.start(mode="login")) == "/login/?error=internal_error"


# --- Several shared Instagram accounts ---


def test_choosing_between_shared_accounts(world: World) -> None:
    small, big = person(followers=10), person()
    world.instagram.accounts = [small, big]
    query = {"mode": "signup", "handle": f"h-{big.username}", "lanes": "food", "accept_terms": "1"}
    assert page(world.back(world.start(**query))) == "/login/?step=account"
    assert SESSION_COOKIE not in world.client.cookies
    pending = world.client.get("/api/v1/auth/pending").json()
    assert pending["step"] == "account"
    assert [a["username"] for a in pending["accounts"]] == [small.username, big.username]

    assert world.post("/auth/pending/account", {"account_id": "someone-elses"}).status_code == 404
    assert error_code(world.post("/auth/pending/account", {"account_id": small.id})) == "below_ig_threshold"
    no_header = world.client.post("/api/v1/auth/pending/account", json={"account_id": big.id})
    assert no_header.status_code == 403
    chosen = world.post("/auth/pending/account", {"account_id": big.id})
    assert chosen.json() == {"next": "/welcome/?new=1"}
    assert world.me().json()["accounts"][0]["username"] == big.username
    assert PENDING_COOKIE not in world.client.cookies
    assert world.redis("KEYS", "pc:pending:*") == []


def test_login_with_several_accounts_only_asks_when_unclear(world: World) -> None:
    asha, ravi, unknown = person(), person(), person()
    world.sign_up(asha)
    new_browser(world).sign_up(ravi)
    browser = new_browser(world)
    world.instagram.accounts = [unknown, asha]
    assert page(browser.back(browser.start(mode="login"))) == "/welcome/"
    assert browser.me().json()["handle"] == f"h-{asha.username}"
    world.instagram.accounts = [asha, ravi]
    assert page(browser.back(browser.start(mode="login"))) == "/login/?step=account"
    world.instagram.accounts = [unknown, person()]
    assert page(browser.back(browser.start(mode="login"))) == "/login/?error=no_account"


def test_a_waiting_sign_in_is_encrypted_and_ends_with_a_pause_or_logout(world: World) -> None:
    world.instagram.accounts = [person(), person()]
    query = {"mode": "signup", "handle": "pending-one", "lanes": "food", "accept_terms": "1"}
    world.back(world.start(**query))
    (key,) = world.redis("KEYS", "pc:pending:*")
    assert "ig-token" not in world.redis("GET", key)
    assert 0 < world.redis("TTL", key) <= 300
    assert world.client.cookies[PENDING_COOKIE] not in key
    flags = world.client.app.state.flags  # type: ignore[attr-defined]
    flags.now = replace(flags.now, signups_enabled=False)
    choice = {"account_id": world.instagram.accounts[0].id}
    assert error_code(world.post("/auth/pending/account", choice)) == "signups_paused"
    assert world.post("/auth/logout").status_code == 204
    assert world.redis("KEYS", "pc:pending:*") == []
    assert error_code(world.client.get("/api/v1/auth/pending")) == "session_expired"


def test_giving_up_on_a_second_step_keeps_an_existing_session(world: World) -> None:
    world.sign_up(person())
    world.instagram.accounts = [person(), person()]
    assert page(world.back(world.start(mode="connect"))) == "/login/?step=account"
    assert world.client.get("/api/v1/auth/pending").json()["mode"] == "connect"
    assert world.client.delete("/api/v1/auth/pending").status_code == 403  # not from our page
    assert world.client.delete("/api/v1/auth/pending", headers=CSRF).status_code == 204
    assert world.redis("KEYS", "pc:pending:*") == []
    assert PENDING_COOKIE not in world.client.cookies
    assert world.me().status_code == 200  # still logged in


# --- Connecting a second account ---


def test_connect_adds_an_account_and_keeps_the_session(world: World) -> None:
    asha, channel = person(), person(Platform.YOUTUBE)
    world.sign_up(asha)
    session = world.client.cookies[SESSION_COOKIE]
    assert world.sign_in(channel, Platform.YOUTUBE, mode="connect") == "/welcome/?connected=youtube"
    assert world.client.cookies[SESSION_COOKIE] == session
    assert [a["platform"] for a in world.me().json()["accounts"]] == ["instagram", "youtube"]
    assert new_browser(world).sign_in(channel, Platform.YOUTUBE, mode="login") == "/welcome/"
    assert world.sign_in(channel, Platform.YOUTUBE, mode="connect") == "/welcome/?connected=youtube"  # again: fine


def test_connect_refuses_other_peoples_and_small_accounts(world: World) -> None:
    asha, ravi = person(), person(Platform.YOUTUBE)
    new_browser(world).sign_up(ravi, platform=Platform.YOUTUBE)
    world.sign_up(asha)
    assert world.sign_in(ravi, Platform.YOUTUBE, mode="connect") == "/welcome/?error=account_linked_elsewhere"
    tiny = person(Platform.YOUTUBE, 5)
    assert world.sign_in(tiny, Platform.YOUTUBE, mode="connect") == "/welcome/?error=below_yt_threshold"
    assert len(world.me().json()["accounts"]) == 1


def test_connect_needs_a_recent_login_from_the_same_browser(world: World) -> None:
    assert page(world.start("youtube", mode="connect")) == "/welcome/?error=login_again"  # not logged in
    world.sign_up(person())
    started = world.start("youtube", mode="connect")
    other = person()
    assert world.sign_up(other) == "/welcome/?new=1"  # someone else logs in on this browser meanwhile
    world.youtube.accounts = [person(Platform.YOUTUBE)]
    world.client.cookies.set(OAUTH_COOKIE, started.cookies[OAUTH_COOKIE])
    assert "state_mismatch" in page(world.back(started, "youtube"))
    world.age_session(minutes=16)
    assert page(world.start("youtube", mode="connect")) == "/welcome/?error=login_again"


# --- Logging out, profile and handles ---


def test_logout(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    world.sign_up(person())
    token = world.client.cookies[SESSION_COOKIE]
    assert world.client.post("/api/v1/auth/logout").status_code == 403  # not from our page
    assert world.post("/auth/logout").status_code == 204
    assert SESSION_COOKIE not in world.client.cookies
    assert world.redis("EXISTS", f"pc:sess:{hash_session_token(token)}") == 0
    assert world.me().status_code == 401
    assert world.post("/auth/logout").status_code == 204  # already logged out

    async def down(*_: object) -> None:
        raise RedisConnectionError("down")

    world.sign_up(person())
    world.instagram.accounts = [person(), person()]
    world.back(world.start(mode="connect"))
    assert len(world.redis("KEYS", "pc:pending:*")) == 1
    monkeypatch.setattr(world.client.app.state.sessions, "delete", down)  # type: ignore[attr-defined]
    assert world.post("/auth/logout").status_code == 204
    assert SESSION_COOKIE not in world.client.cookies  # this device is logged out either way
    assert world.redis("KEYS", "pc:pending:*") == []  # one failure doesn't keep the other from being deleted


def test_lanes_can_change_but_the_handle_cannot(world: World) -> None:
    world.sign_up(person())
    changed = world.client.patch("/api/v1/me", json={"lanes": ["Comedy"]}, headers=CSRF)
    assert changed.json()["lanes"] == ["comedy"]
    assert world.me().json()["lanes"] == ["comedy"]
    assert error_code(world.client.patch("/api/v1/me", json={"lanes": []}, headers=CSRF)) == "invalid_lanes"
    assert world.client.patch("/api/v1/me", json={"lanes": ["food"], "handle": "x"}, headers=CSRF).status_code == 422
    assert world.client.patch("/api/v1/me", json={"lanes": ["food"]}).status_code == 403


def test_responses_never_contain_tokens(world: World) -> None:
    world.sign_up(person())
    body = world.me().text
    assert "token" not in body
    assert "id-" not in body


def test_handle_availability(world: World) -> None:
    asha = person()
    world.sign_up(asha)

    def ask(handle: str) -> Any:
        return world.client.get(f"/api/v1/creators/handles/{handle}/availability").json()

    taken = f"h-{asha.username}"
    assert ask(taken.upper()) == {"handle": taken, "available": False, "reason": "taken"}
    assert ask("ab")["reason"] == "invalid"
    assert ask("admin")["reason"] == "reserved"
    assert ask("free-one") == {"handle": "free-one", "available": True, "reason": None}
    for _ in range(26):
        ask("free-one")
    assert ask("free-one")["error"]["code"] == "rate_limited"


def test_endpoints_do_not_hold_two_connections(world: World) -> None:
    """Or many requests at once would each hold one, wait for a second, and stop the whole API."""
    world.sign_up(person())
    engine = world.client.app.state.db.engine  # type: ignore[attr-defined]
    engine.pool._max_overflow = 1 - engine.pool.size()  # one connection in total
    engine.pool._timeout = 1
    assert world.post("/me/two-factor/setup").status_code == 200


# --- Two-factor authentication ---


def test_2fa_from_setup_to_login(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    phone = new_browser(world)
    phone.sign_in(asha, mode="login")
    setup = world.post("/me/two-factor/setup").json()
    assert f"secret={setup['secret']}" in setup["uri"]
    assert world.me().json()["two_factor"]["enabled"] is False
    assert error_code(world.post("/me/two-factor/confirm", {"code": "000000"})) == "invalid_code"
    confirmed = world.post("/me/two-factor/confirm", {"code": code_for(setup["secret"])})
    assert len(confirmed.json()["recovery_codes"]) == 10
    assert world.me().json()["two_factor"] == {"enabled": True, "recovery_codes_left": 10}
    assert phone.me().status_code == 401  # other devices are logged out
    (row,) = world.sql("SELECT * FROM creator_two_factor ORDER BY created_at DESC LIMIT 1")
    assert setup["secret"] not in row["secret_enc"]
    assert not set(confirmed.json()["recovery_codes"]) & set(row["recovery_code_hashes"])
    assert error_code(world.post("/me/two-factor/setup")) == "two_factor_on"

    before = world.sql("SELECT access_token_enc FROM social_accounts WHERE platform_user_id = $1", asha.id)
    assert phone.sign_in(asha, mode="login") == "/login/?step=code"
    assert phone.me().status_code == 401  # nothing is open yet, and nothing was saved
    assert world.sql("SELECT access_token_enc FROM social_accounts WHERE platform_user_id = $1", asha.id) == before
    assert phone.client.get("/api/v1/auth/pending").json() == {
        "step": "code",
        "platform": "instagram",
        "mode": "login",
        "accounts": [],
    }
    code = code_for(setup["secret"])
    assert error_code(phone.post("/auth/pending/two-factor", {"code": code})) == "invalid_code"  # used at setup
    world.allow_next_code(asha)
    spaced = f"{code[:3]} {code[3:]}"
    assert phone.post("/auth/pending/two-factor", {"code": spaced}).json() == {"next": "/welcome/"}
    assert phone.me().status_code == 200
    assert world.sql("SELECT access_token_enc FROM social_accounts WHERE platform_user_id = $1", asha.id) != before


def test_2fa_also_guards_signup_and_shared_accounts(world: World) -> None:
    asha, ravi = person(), person()
    new_browser(world).sign_up(ravi)
    world.sign_up(asha)
    secret, _ = world.turn_on_2fa()
    world.allow_next_code(asha)
    browser = new_browser(world)
    assert browser.sign_up(asha, "whatever-x") == "/login/?step=code"
    world.instagram.accounts = [asha, ravi]
    assert page(browser.back(browser.start(mode="login"))) == "/login/?step=account"
    chosen = browser.post("/auth/pending/account", {"account_id": asha.id})
    assert chosen.json() == {"next": "/login/?step=code"}
    assert browser.me().status_code == 401
    assert browser.post("/auth/pending/account", {"account_id": ravi.id}).status_code == 404  # no way around
    assert browser.post("/auth/pending/two-factor", {"code": code_for(secret)}).status_code == 200


def test_2fa_turned_on_while_a_choice_is_waiting_still_counts(world: World) -> None:
    asha, ravi = person(), person()
    new_browser(world).sign_up(ravi)
    world.sign_up(asha)
    thief = new_browser(world)
    world.instagram.accounts = [asha, ravi]
    thief.back(thief.start(mode="login"))
    world.turn_on_2fa()
    assert thief.post("/auth/pending/account", {"account_id": asha.id}).json() == {"next": "/login/?step=code"}


def test_2fa_turned_on_during_a_login_ends_that_login(world: World, monkeypatch: pytest.MonkeyPatch) -> None:
    asha = person()
    world.sign_up(asha)
    thief = new_browser(world)
    real = oauth._new_session

    async def slow(*args: Any) -> str:
        """The row appears after the login looked, and before its session exists."""
        connection = await asyncpg.connect(world.dsn)
        await connection.execute(
            "INSERT INTO creator_two_factor (creator_id, secret_enc, last_used_step, recovery_code_hashes) "
            "SELECT creator_id, 'x', 0, '{}' FROM social_accounts WHERE platform_user_id = $1",
            asha.id,
        )
        await connection.close()
        return await real(*args)

    monkeypatch.setattr(oauth, "_new_session", slow)
    assert thief.sign_in(asha, mode="login") == "/login/?error=session_expired"
    assert SESSION_COOKIE not in thief.client.cookies


def test_recovery_codes_work_once_and_can_be_replaced(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    _, codes = world.turn_on_2fa()
    phone = new_browser(world)
    phone.sign_in(asha, mode="login")
    assert phone.post("/auth/pending/two-factor", {"code": codes[0].upper().replace("-", " ")}).status_code == 200
    assert phone.me().json()["two_factor"]["recovery_codes_left"] == 9
    phone.sign_in(asha, mode="login")
    assert error_code(phone.post("/auth/pending/two-factor", {"code": codes[0]})) == "invalid_code"
    new = world.post("/me/two-factor/recovery-codes", {"code": codes[1]}).json()["recovery_codes"]
    assert error_code(phone.post("/auth/pending/two-factor", {"code": codes[2]})) == "invalid_code"
    assert phone.post("/auth/pending/two-factor", {"code": new[0]}).status_code == 200


def test_guessing_is_limited_across_every_endpoint_but_recovery_codes_still_work(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    secret, codes = world.turn_on_2fa()  # one try used
    world.allow_next_code(asha)
    thief = new_browser(world)
    thief.sign_in(asha, mode="login")
    for _ in range(2):
        assert error_code(thief.post("/auth/pending/two-factor", {"code": "000000"})) == "invalid_code"
    for _ in range(2):
        assert error_code(world.post("/me/two-factor/disable", {"code": "000000"})) == "invalid_code"
    blocked = thief.post("/auth/pending/two-factor", {"code": code_for(secret)})
    assert (blocked.status_code, error_code(blocked)) == (429, "rate_limited")
    assert int(blocked.headers["retry-after"]) > 0
    assert thief.post("/auth/pending/two-factor", {"code": codes[0]}).status_code == 200


def test_turning_2fa_off_needs_a_code(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    assert error_code(world.post("/me/two-factor/disable", {"code": "123456"})) == "two_factor_off"
    secret, _ = world.turn_on_2fa()
    world.allow_next_code(asha)
    assert error_code(world.post("/me/two-factor/disable", {"code": "000000"})) == "invalid_code"
    assert world.post("/me/two-factor/disable", {"code": code_for(secret)}).status_code == 204
    assert new_browser(world).sign_in(asha, mode="login") == "/welcome/"


def test_an_old_session_cannot_turn_on_2fa(world: World) -> None:
    world.sign_up(person())
    world.age_session(minutes=16)
    assert error_code(world.post("/me/two-factor/setup")) == "login_again"
    assert error_code(world.post("/me/two-factor/confirm", {"code": "123456"})) == "session_expired"


def test_a_code_used_by_two_requests_at_once_counts_once(world: World) -> None:
    asha = person()
    world.sign_up(asha)
    secret, _ = world.turn_on_2fa()
    world.allow_next_code(asha)
    app = world.client.app
    cookies = {SESSION_COOKIE: world.client.cookies[SESSION_COOKIE]}

    async def both(code: str) -> list[int]:
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app), base_url="http://testserver") as client:  # type: ignore[arg-type]
            url = "/api/v1/me/two-factor/recovery-codes"
            answers = await asyncio.gather(
                *(client.post(url, json={"code": code}, headers=CSRF, cookies=cookies) for _ in range(2))
            )
        return sorted(answer.status_code for answer in answers)

    assert world.client.portal
    assert world.client.portal.call(both, code_for(secret)) == [200, 400]
