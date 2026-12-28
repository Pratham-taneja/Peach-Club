"""Shared helpers for the sync, stats and deletion tests: accounts straight in the database, and a fake platform."""

from __future__ import annotations

import asyncio
import json
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from typing import Any

import asyncpg
from pydantic import SecretStr
from sqlalchemy.engine import URL

from app.core.config import Settings
from app.core.crypto import LocalKeyCipher
from app.db.credentials import UrlCredentials
from app.db.session import Database
from app.modules.social.metrics import MetricSummary
from app.modules.social.providers.base import (
    ContentStats,
    DemographicSet,
    MonthViews,
    Platform,
    Post,
    Profile,
    ProviderError,
    TokenSet,
)
from tests.db import DatabaseUrls

CIPHER = LocalKeyCipher({"k1": b"test-key-test-key-test-key-test-"}, "k1")


@dataclass
class FakePlatform:
    """Answers a sync. ``fail`` maps a step (refresh, profile, content, demographics) to the error it raises."""

    platform: Platform
    followers: int | None = 5000
    fail: dict[str, Exception] = field(default_factory=dict)
    must_refresh: bool = False
    demographics: list[DemographicSet] = field(
        default_factory=lambda: [
            DemographicSet("followers", "gender", [{"key": "F", "value": 7, "pct": 70.0}]),
            DemographicSet("followers", "country", [{"key": "IN", "value": 9, "pct": 90.0}]),
        ]
    )
    posts: list[Post] = field(default_factory=list)
    months: list[MonthViews] = field(default_factory=list)
    calls: list[str] = field(default_factory=list)
    tokens_used: list[str] = field(default_factory=list)
    revoked: list[str] = field(default_factory=list)
    pause: dict[str, asyncio.Event] = field(default_factory=dict)  # a step waits for its event
    reached: asyncio.Event = field(default_factory=asyncio.Event)  # set when a paused step is reached
    issues_refresh_tokens: bool = False
    required_scopes: tuple[str, ...] = ("read",)

    async def _step(self, name: str, token: str) -> None:
        self.calls.append(name)
        self.tokens_used.append(token)
        if name in self.pause:
            self.reached.set()
            await self.pause[name].wait()
        if name in self.fail:
            raise self.fail[name]

    def needs_refresh(self, token_set: TokenSet) -> bool:
        return self.must_refresh

    async def refresh(self, token_set: TokenSet) -> TokenSet:
        await self._step("refresh", token_set.refresh_token or "")
        return TokenSet("fresh-access", expires_at=datetime.now(UTC) + timedelta(hours=1), refresh_token="fresh")

    async def fetch_profile(self, access_token: str, account_id: str) -> Profile:
        await self._step("profile", access_token)
        return Profile(account_id, "new-name", "New Name", "https://img.example/a.jpg", self.followers, 42)

    async def fetch_content_stats(self, access_token: str, profile: Profile) -> ContentStats:
        await self._step("content", access_token)
        summary = MetricSummary(
            sample_size=15,
            avg_views=1000.5,
            median_views=900.0,
            er_by_followers=0.048212345,
            er_by_views=0.05,
            by_format={"long": {"sample_size": 15, "avg_views": 1000.5}},
        )
        return ContentStats(summary, raw={"videos": [{"id": "v1"}]}, posts=self.posts)

    async def fetch_demographics(self, access_token: str, profile: Profile) -> list[DemographicSet]:
        await self._step("demographics", access_token)
        return self.demographics

    async def fetch_monthly_views(self, access_token: str, profile: Profile) -> list[MonthViews]:
        await self._step("months", access_token)
        return self.months

    async def revoke(self, token_set: TokenSet) -> bool:
        await self._step("revoke", token_set.refresh_token or token_set.access_token)
        self.revoked.append(token_set.refresh_token or token_set.access_token)
        return True


def provider_error(platform: Platform, kind: Any, **details: Any) -> ProviderError:
    return ProviderError(platform, kind, **details)


@dataclass
class Store:
    """The database as the app sees it, plus a plain connection for arranging and checking."""

    database: Database
    conn: asyncpg.Connection

    @property
    def db(self) -> Any:
        return self.database.sessionmaker

    async def creator(self, **columns: Any) -> uuid.UUID:
        return await self._insert("creators", {"handle": f"s-{uuid.uuid4().hex[:12]}", "lanes": ["food"]} | columns)

    async def account(
        self, platform: Platform = Platform.YOUTUBE, creator: uuid.UUID | None = None, **columns: Any
    ) -> uuid.UUID:
        values = {
            "creator_id": creator or await self.creator(),
            "platform": platform.value,
            "platform_user_id": uuid.uuid4().hex,
            "username": "old-name",
            "access_token_enc": CIPHER.encrypt("access"),
            "refresh_token_enc": CIPHER.encrypt("refresh"),
        }
        return await self._insert("social_accounts", values | columns)

    async def snapshot(self, account: uuid.UUID, days_ago: float = 0, **columns: Any) -> None:
        when = datetime.now(UTC) - timedelta(days=days_ago)
        await self._insert(
            "metric_snapshots", {"social_account_id": account, "captured_at": when, "sample_size": 5} | columns
        )

    async def audience(self, account: uuid.UUID, dimension: str, days_ago: float = 0, key: str = "IN") -> None:
        await self._insert(
            "audience_demographics",
            {
                "social_account_id": account,
                "captured_at": datetime.now(UTC) - timedelta(days=days_ago),
                "audience": "followers",
                "dimension": dimension,
                "data": json.dumps([{"key": key, "value": 3, "pct": 100.0}]),
            },
        )

    async def _insert(self, table: str, values: dict[str, Any]) -> Any:
        marks = ", ".join(f"${i}" for i in range(1, len(values) + 1))
        query = f"INSERT INTO {table} ({', '.join(values)}) VALUES ({marks}) RETURNING id"  # noqa: S608
        return await self.conn.fetchval(query, *values.values())

    async def row(self, account: uuid.UUID) -> asyncpg.Record | None:
        return await self.conn.fetchrow("SELECT * FROM social_accounts WHERE id = $1", account)

    async def get(self, account: uuid.UUID, column: str) -> Any:
        row = await self.row(account)
        assert row is not None
        return row[column]

    async def count(self, table: str, account: uuid.UUID) -> int:
        query = f"SELECT count(*) FROM {table} WHERE social_account_id = $1"  # noqa: S608
        return int(await self.conn.fetchval(query, account))


@asynccontextmanager
async def open_store(url: URL, settings: Settings) -> AsyncIterator[Store]:
    """Starts without creators, because the worker's statements look at the whole table."""
    dsn = DatabaseUrls.asyncpg_dsn(url)
    database = Database(UrlCredentials(SecretStr(dsn)), settings)
    connection = await asyncpg.connect(dsn)
    for table in ("creators", "provider_quota_usage", "deletion_requests"):
        await connection.execute(f"DELETE FROM {table}")  # noqa: S608
    try:
        yield Store(database, connection)
    finally:
        await connection.close()
        await database.dispose()
