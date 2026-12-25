"""Redis outage handling added at M3 integration: the shared circuit, fast failures, no 500s."""

from __future__ import annotations

import time
import uuid
from typing import Annotated

import pytest
from fastapi import APIRouter, Depends
from fastapi.testclient import TestClient
from redis.exceptions import RedisError
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.core.errors import AppError, ErrorCode
from app.core.rate_limit import RateLimiter, rate_limit_dependency
from app.core.redis import RedisCircuit, RedisUnavailableError
from app.core.security import SessionStore, verify_oauth_state
from app.main import create_app
from app.modules.auth.deps import current_creator
from app.modules.creators.models import Creator
from tests.conftest import make_settings


class Clock:
    def __init__(self) -> None:
        self.now = 0.0

    def __call__(self) -> float:
        return self.now


class SlowBrokenRedis:
    """Counts calls; every call fails the way a hung Redis does (after the socket timeout)."""

    def __init__(self) -> None:
        self.calls = 0

    def register_script(self, _lua: str) -> object:
        async def run(*_args: object, **_kwargs: object) -> object:
            self.calls += 1
            raise RedisTimeoutError("timed out")

        return run

    def pipeline(self, **_: object) -> object:
        self.calls += 1
        raise RedisTimeoutError("timed out")


async def test_rate_limiter_skips_redis_while_the_circuit_is_open() -> None:
    clock = Clock()
    redis = SlowBrokenRedis()
    limiter = RateLimiter(redis, RedisCircuit(cooldown_seconds=5, clock=clock))  # type: ignore[arg-type]
    for _ in range(100):
        assert (await limiter.hit("api", "1.2.3.4", limit=1000, window_seconds=60)).allowed
    assert redis.calls == 1  # one timeout, then the in-memory fallback without touching Redis
    clock.now = 6
    await limiter.hit("api", "1.2.3.4", limit=1000, window_seconds=60)
    assert redis.calls == 2  # cooldown over: Redis is tried again


async def test_session_lookups_fail_fast_while_the_circuit_is_open() -> None:
    clock = Clock()
    redis = SlowBrokenRedis()
    circuit = RedisCircuit(cooldown_seconds=5, clock=clock)
    store = SessionStore(redis, circuit)  # type: ignore[arg-type]
    with pytest.raises(RedisError):
        await store.get("token")
    for _ in range(50):
        with pytest.raises(RedisUnavailableError):
            await store.get("token")
    with pytest.raises(RedisUnavailableError):
        await store.create(uuid.uuid4())
    assert redis.calls == 1


def test_non_ascii_state_cookie_is_a_state_mismatch_not_a_crash() -> None:
    with pytest.raises(AppError) as excinfo:
        verify_oauth_state("é.é", "x" * 32, expected_state="nonce", expected_platform="instagram")
    assert excinfo.value.code is ErrorCode.STATE_MISMATCH


def test_app_without_redis_has_no_sessions_and_still_rate_limits() -> None:
    app = create_app(make_settings())
    assert app.state.sessions is None
    router = APIRouter()

    @router.get("/api/v1/_test/limited", dependencies=[Depends(rate_limit_dependency("t", limit=1, window_seconds=60))])
    async def limited() -> dict[str, bool]:
        return {"ok": True}

    app.include_router(router)
    with TestClient(app) as client:
        assert client.get("/api/v1/_test/limited").status_code == 200
        blocked = client.get("/api/v1/_test/limited")
    assert blocked.status_code == 429
    assert int(blocked.headers["retry-after"]) >= 1


def test_unreachable_redis_means_not_ready_and_try_again_but_never_500() -> None:
    # Nothing listens on port 1. The database is configured but never reached: the session lookup fails first.
    unreachable = make_settings(redis_url="redis://127.0.0.1:1/0", database_url="postgresql://u:p@127.0.0.1:1/db")
    app = create_app(unreachable)
    router = APIRouter()

    @router.get("/api/v1/_test/me")
    async def me(creator: Annotated[Creator, Depends(current_creator)]) -> dict[str, str]:
        return {"handle": creator.handle}

    @router.get("/api/v1/_test/limited", dependencies=[Depends(rate_limit_dependency("t", limit=5, window_seconds=60))])
    async def limited() -> dict[str, bool]:
        return {"ok": True}

    app.include_router(router)
    with TestClient(app, raise_server_exceptions=False) as client:
        ready = client.get("/api/v1/health/ready")
        assert ready.status_code == 503
        assert ready.json()["checks"]["redis"] is False
        started = time.monotonic()  # time the requests below, not the readiness probe
        client.cookies.set("pc_session", "some-token")
        for _ in range(20):
            response = client.get("/api/v1/_test/me")
            assert response.status_code == 503
            assert response.json()["error"]["code"] == "service_unavailable"
        client.cookies.clear()
        assert client.get("/api/v1/_test/limited").status_code == 200  # in-memory fallback
        assert time.monotonic() - started < 3  # the circuit keeps 20 requests from each waiting on Redis
