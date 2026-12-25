"""Integration tests against real Redis 7 + PostgreSQL 16 (sessions, CSRF, rate limiting, readiness).

Need TEST_REDIS_URL and TEST_DATABASE_ADMIN_URL (tests/redis_support.py, tests/db.py); skipped otherwise.
"""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Annotated

import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
from pydantic import SecretStr
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from app.core.config import Settings
from app.core.cookies import SESSION_COOKIE
from app.core.rate_limit import rate_limit_dependency
from app.core.security import (
    CLIENT_HEADER_NAME,
    CLIENT_HEADER_VALUE,
    SESSION_TTL_SECONDS,
    SessionStore,
    hash_session_token,
)
from app.db.credentials import UrlCredentials
from app.db.session import Database
from app.main import create_app
from app.modules.auth.deps import current_creator, limit_creator_requests
from app.modules.creators.models import Creator
from tests.conftest import make_settings
from tests.db import DatabaseUrls


def _settings(database: DatabaseUrls, redis_url: str) -> Settings:
    return make_settings(database_url=DatabaseUrls.asyncpg_dsn(database.app), redis_url=redis_url)


async def _add_creators(database: DatabaseUrls, *creators: Creator) -> list[uuid.UUID]:
    db = Database(UrlCredentials(SecretStr(DatabaseUrls.asyncpg_dsn(database.app))), make_settings())
    try:
        async with db.sessionmaker() as session, session.begin():
            session.add_all(creators)
            await session.flush()
            return [creator.id for creator in creators]
    finally:
        await db.dispose()


async def test_session_store_hashes_tokens_refreshes_and_revokes(clean_redis: tuple[str, Redis]) -> None:
    _, redis = clean_redis
    store = SessionStore(redis)
    creator_id = uuid.uuid4()

    token1, data1 = await store.create(creator_id, user_agent="Mozilla/5.0", ip="203.0.113.1")
    token2, _ = await store.create(creator_id)
    assert data1.creator_id == str(creator_id)

    # Raw token is never stored in Redis; only SHA-256 hash keys exist.
    assert await redis.get(token1) is None
    sess_key = f"pc:sess:{hash_session_token(token1)}"
    assert await redis.get(sess_key) is not None

    loaded = await store.get(token1)
    assert loaded is not None
    assert loaded[1] is False  # fresh session, no refresh needed yet

    # Not visited for a while: the next visit gives it 30 days again.
    await redis.expire(sess_key, 3600)
    refreshed = await store.get(token1)
    assert refreshed is not None
    assert refreshed[1] is True
    assert await redis.ttl(sess_key) > SESSION_TTL_SECONDS - 60

    await store.delete(token1)
    assert await store.get(token1) is None
    assert await store.get(token2) is not None

    deleted_count = await store.delete_all_for_creator(creator_id)
    assert deleted_count == 1
    assert await store.get(token2) is None


async def test_ended_sessions_are_forgotten_at_the_next_login(clean_redis: tuple[str, Redis]) -> None:
    _, redis = clean_redis
    store = SessionStore(redis)
    creator_id = uuid.uuid4()
    creator_key = f"pc:creator_sessions:{creator_id}"
    ended, _ = await store.create(creator_id)
    active, _ = await store.create(creator_id)
    await redis.delete(f"pc:sess:{hash_session_token(ended)}")  # as when its time is up
    newest, _ = await store.create(creator_id)
    assert await redis.smembers(creator_key) == {hash_session_token(active), hash_session_token(newest)}
    assert await redis.ttl(creator_key) > SESSION_TTL_SECONDS - 60
    assert await redis.ttl(f"pc:sess:{hash_session_token(newest)}") > SESSION_TTL_SECONDS - 60
    assert await store.delete_all_for_creator(creator_id) == 2
    assert await store.get(active) is None
    assert await store.get(newest) is None


async def _set_age(redis: Redis, token: str, *, days: float, ttl_days: float) -> None:
    key = f"pc:sess:{hash_session_token(token)}"
    data = json.loads(await redis.get(key))
    data["created_at"] = (datetime.now(UTC) - timedelta(days=days)).isoformat()
    await redis.set(key, json.dumps(data), ex=int(ttl_days * 86400))


@pytest.mark.parametrize(
    ("days_old", "ttl_days", "expected_ttl_days"),
    [
        (0.5, 29.5, None),  # visited today: nothing to renew
        (2, 28, 30),  # once a day, so Safari's 7-day limit never catches a weekly visitor
        (80, 8, 10),  # never past 90 days in total
        (89.5, 0.4, None),
    ],
)
async def test_sessions_are_renewed_daily_up_to_90_days(
    clean_redis: tuple[str, Redis], days_old: float, ttl_days: float, expected_ttl_days: float | None
) -> None:
    _, redis = clean_redis
    store = SessionStore(redis)
    token, _ = await store.create(uuid.uuid4())
    await _set_age(redis, token, days=days_old, ttl_days=ttl_days)
    loaded = await store.get(token)
    assert loaded is not None
    assert loaded[1] is (expected_ttl_days is not None)
    ttl = await redis.ttl(f"pc:sess:{hash_session_token(token)}")
    assert ttl == pytest.approx((expected_ttl_days or ttl_days) * 86400, abs=60)


async def test_sessions_end_after_90_days_however_active(clean_redis: tuple[str, Redis]) -> None:
    _, redis = clean_redis
    store = SessionStore(redis)
    token, _ = await store.create(uuid.uuid4())
    await _set_age(redis, token, days=90.01, ttl_days=20)
    assert await store.get(token) is None


async def test_current_creator_csrf_sliding_cookie_and_rate_limiting(
    test_database: DatabaseUrls,
    clean_redis: tuple[str, Redis],
) -> None:
    url, redis = clean_redis
    settings = _settings(test_database, url)
    suffix = uuid.uuid4().hex[:8]
    active_id, suspended_id = await _add_creators(
        test_database,
        Creator(handle=f"ananya-{suffix}", lanes=["fashion"]),
        Creator(handle=f"paused-{suffix}", lanes=["tech"], status="suspended"),
    )

    store = SessionStore(redis)
    active_token, _ = await store.create(active_id)
    suspended_token, _ = await store.create(suspended_id)

    app = create_app(settings)
    router = APIRouter(prefix="/api/v1/_test")

    @router.get("/me")
    async def get_me(creator: Annotated[Creator, Depends(limit_creator_requests)]) -> dict[str, str]:
        return {"handle": creator.handle}

    @router.post("/me")
    async def post_me(creator: Annotated[Creator, Depends(current_creator)]) -> dict[str, str]:
        return {"handle": creator.handle}

    @router.get("/limited", dependencies=[Depends(rate_limit_dependency("test_rl", limit=2, window_seconds=60))])
    async def limited() -> dict[str, bool]:
        return {"ok": True}

    app.include_router(router)

    with TestClient(app) as client:
        # Readiness includes both DB and Redis.
        ready = client.get("/api/v1/health/ready")
        assert ready.status_code == 200, ready.json()
        assert ready.json() == {"status": "ok", "checks": {"database": True, "schema": True, "redis": True}}

        # Missing auth -> 401.
        assert client.get("/api/v1/_test/me").status_code == 401

        # Cookie auth on GET -> 200.
        client.cookies.set(SESSION_COOKIE, active_token)
        ok = client.get("/api/v1/_test/me")
        assert ok.status_code == 200
        assert ok.json() == {"handle": f"ananya-{suffix}"}

        # A renewed session renews the browser's cookie too.
        await redis.expire(f"pc:sess:{hash_session_token(active_token)}", 600)
        refreshed_resp = client.get("/api/v1/_test/me")
        assert refreshed_resp.status_code == 200
        assert SESSION_COOKIE in refreshed_resp.cookies

        # Cookie auth on POST requires X-PeachClub-Client: web and safe Origin/Sec-Fetch-Site.
        assert client.post("/api/v1/_test/me").status_code == 403
        assert (
            client.post(
                "/api/v1/_test/me",
                headers={CLIENT_HEADER_NAME: CLIENT_HEADER_VALUE, "Origin": "https://evil.example"},
            ).status_code
            == 403
        )
        assert (
            client.post(
                "/api/v1/_test/me",
                headers={
                    CLIENT_HEADER_NAME: CLIENT_HEADER_VALUE,
                    "Origin": "http://localhost:5173",
                    "Sec-Fetch-Site": "same-site",
                },
            ).status_code
            == 200
        )

        # Bearer auth bypasses CSRF header requirement (no cookie sent).
        client.cookies.clear()
        assert client.post("/api/v1/_test/me", headers={"Authorization": f"Bearer {active_token}"}).status_code == 200

        # Suspended creator rejected with 403.
        client.cookies.set(SESSION_COOKIE, suspended_token)
        assert client.get("/api/v1/_test/me").status_code == 403
        client.cookies.clear()

        # Redis-backed rate limit enforces 429 with Retry-After.
        assert client.get("/api/v1/_test/limited").status_code == 200
        assert client.get("/api/v1/_test/limited").status_code == 200
        blocked = client.get("/api/v1/_test/limited")
        assert blocked.status_code == 429
        assert blocked.json()["error"]["code"] == "rate_limited"
        assert int(blocked.headers["retry-after"]) >= 1


async def test_redis_outage_is_a_503_and_not_ready(
    test_database: DatabaseUrls,
    clean_redis: tuple[str, Redis],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    url, _ = clean_redis
    settings = _settings(test_database, url)

    app = create_app(settings)
    router = APIRouter(prefix="/api/v1/_test")

    @router.get("/me")
    async def get_me(creator: Annotated[Creator, Depends(current_creator)]) -> dict[str, str]:
        return {"handle": creator.handle}

    app.include_router(router)

    with TestClient(app) as client:

        async def broken_get(_self: SessionStore, _token: str) -> None:
            raise RedisConnectionError("redis down")

        async def broken_ping(*_args: object, **_kwargs: object) -> bool:
            raise RedisConnectionError("redis down")

        monkeypatch.setattr(SessionStore, "get", broken_get)
        monkeypatch.setattr(Redis, "ping", broken_ping)

        client.cookies.set(SESSION_COOKIE, "some-token")
        res = client.get("/api/v1/_test/me")
        assert res.status_code == 503  # not 401: logging in again needs Redis too, and the session is still there
        assert res.json()["error"]["code"] == "service_unavailable"
        assert int(res.headers["retry-after"]) >= 1

        ready = client.get("/api/v1/health/ready")
        assert ready.status_code == 503
        assert ready.json() == {"status": "unavailable", "checks": {"database": True, "schema": True, "redis": False}}
