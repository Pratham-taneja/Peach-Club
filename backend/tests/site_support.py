"""One browser on our site, end to end over HTTP against real Postgres and Redis.

Google and Meta are replaced by :class:`FakeProvider`: "signing in" there means setting ``provider.accounts``.
Every test uses its own account ids and handles, because the database is shared by the whole run.
"""

from __future__ import annotations

import asyncio
import json
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import asyncpg
import httpx
from fastapi.testclient import TestClient
from redis.asyncio import Redis
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.core import totp
from app.core.config import Settings
from app.core.cookies import SESSION_COOKIE
from app.core.flags import FeatureFlags
from app.core.security import hash_session_token
from app.main import create_app
from app.modules.social import removal
from app.modules.social.providers.base import Account, Platform, Profile, ProviderError, SocialProvider, TokenSet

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
    revoked: list[str] = field(default_factory=list)
    revoke_works: bool = True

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

    async def revoke(self, token_set: TokenSet) -> bool:
        self.revoked.append(token_set.refresh_token or token_set.access_token)
        return self.revoke_works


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

    def script(self, sql: str) -> None:
        """Several statements at once, without parameters."""

        async def run() -> None:
            connection = await asyncpg.connect(self.dsn)
            try:
                await connection.execute(sql)
            finally:
                await connection.close()

        asyncio.run(run())

    def redis(self, *command: Any) -> Any:
        async def run() -> Any:
            async with Redis.from_url(self.redis_url, decode_responses=True) as redis:
                return await redis.execute_command(*command)

        return asyncio.run(run())

    def purge(self) -> None:
        async def run() -> None:
            engine = create_async_engine(self.dsn.replace("postgresql://", "postgresql+asyncpg://"))
            try:
                await removal.purge(async_sessionmaker(engine), youtube_terms=False)
            finally:
                await engine.dispose()

        asyncio.run(run())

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


def world_settings(dsn: str, redis_url: str) -> dict[str, Any]:
    return {
        "database_url": dsn,
        "redis_url": redis_url,
        "frontend_url": SITE,
        "ig_app_secret": "test-app-secret",  # signs what "Meta" sends
        "token_enc_keys": json.dumps({"k1": KEY}),
        "token_enc_active_key_id": "k1",
    }


@contextmanager
def open_world(settings: Settings, dsn: str, redis_url: str) -> Iterator[World]:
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
        yield World(client, instagram, youtube, redis_url, dsn)


def new_browser(world: World) -> World:
    client = TestClient(world.client.app, follow_redirects=False)
    client.portal = world.client.portal  # same event loop: the app's connections belong to it
    return replace(world, client=client)
