"""Unit tests for OAuth state signing, CSRF validation and rate-limiter Redis fallback."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import time

import pytest
from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from redis.exceptions import ConnectionError as RedisConnectionError

from app.core.errors import AppError, ErrorCode, register_exception_handlers
from app.core.middleware import SecurityHeaders
from app.core.rate_limit import InMemoryWindowLimiter, RateLimiter
from app.core.security import (
    CLIENT_HEADER_NAME,
    CLIENT_HEADER_VALUE,
    OAuthStatePayload,
    hash_session_token,
    sign_oauth_state,
    verify_csrf,
    verify_oauth_state,
)
from app.main import create_app
from tests.conftest import make_settings

SECRET = "test-secret-key-at-least-32-bytes-long"


def test_oauth_state_sign_and_verify_round_trip() -> None:
    payload = OAuthStatePayload(
        state="nonce-123",
        platform="instagram",
        mode="signup",
        handle="priya",
        lanes=["beauty", "food"],
    )
    signed = sign_oauth_state(payload, SECRET)
    verified = verify_oauth_state(signed, SECRET, expected_state="nonce-123", expected_platform="instagram")
    assert verified.mode == "signup"
    assert verified.handle == "priya"
    assert verified.lanes == ["beauty", "food"]


def test_oauth_state_rejects_missing_expired_tampered_or_wrong_platform() -> None:
    with pytest.raises(AppError) as missing:
        verify_oauth_state(None, SECRET, expected_state="n", expected_platform="instagram")
    assert missing.value.code is ErrorCode.SESSION_EXPIRED

    payload = OAuthStatePayload(state="nonce-1", platform="instagram", mode="login")
    signed = sign_oauth_state(payload, SECRET)

    with pytest.raises(AppError) as bad_sig:
        verify_oauth_state(signed + "x", SECRET, expected_state="nonce-1", expected_platform="instagram")
    assert bad_sig.value.code is ErrorCode.STATE_MISMATCH

    with pytest.raises(AppError) as bad_platform:
        verify_oauth_state(signed, SECRET, expected_state="nonce-1", expected_platform="youtube")
    assert bad_platform.value.code is ErrorCode.STATE_MISMATCH

    with pytest.raises(AppError) as bad_nonce:
        verify_oauth_state(signed, SECRET, expected_state="other", expected_platform="instagram")
    assert bad_nonce.value.code is ErrorCode.STATE_MISMATCH

    # Non-ASCII query param must return 400 STATE_MISMATCH, never crash with TypeError.
    with pytest.raises(AppError) as non_ascii_nonce:
        verify_oauth_state(signed, SECRET, expected_state="ü", expected_platform="instagram")
    assert non_ascii_nonce.value.code is ErrorCode.STATE_MISMATCH

    expired = sign_oauth_state(
        OAuthStatePayload(state="nonce-1", platform="instagram", mode="login", exp=int(time.time()) - 1),
        SECRET,
    )
    with pytest.raises(AppError) as exp_err:
        verify_oauth_state(expired, SECRET, expected_state="nonce-1", expected_platform="instagram")
    assert exp_err.value.code is ErrorCode.SESSION_EXPIRED

    # Boolean exp must be rejected (in Python bool subclasses int).
    raw_b64 = base64.urlsafe_b64encode(
        json.dumps({"state": "nonce-1", "platform": "instagram", "mode": "login", "exp": True}).encode()
    ).rstrip(b"=")
    sig_b64 = base64.urlsafe_b64encode(hmac.new(SECRET.encode(), raw_b64, hashlib.sha256).digest()).rstrip(b"=")
    with pytest.raises(AppError) as bool_exp:
        verify_oauth_state(
            f"{raw_b64.decode()}.{sig_b64.decode()}",
            SECRET,
            expected_state="nonce-1",
            expected_platform="instagram",
        )
    assert bool_exp.value.code is ErrorCode.SESSION_EXPIRED


def test_oauth_state_connect_mode_binds_session_hash() -> None:
    sess_hash = hash_session_token("creator-session-token-1")
    signed = sign_oauth_state(
        OAuthStatePayload(
            state="nonce-c",
            platform="youtube",
            mode="connect",
            creator_id="uuid-1",
            session_hash=sess_hash,
        ),
        SECRET,
    )
    verified = verify_oauth_state(
        signed,
        SECRET,
        expected_state="nonce-c",
        expected_platform="youtube",
        expected_session_hash=sess_hash,
    )
    assert verified.creator_id == "uuid-1"

    with pytest.raises(AppError) as cross_session:
        verify_oauth_state(
            signed,
            SECRET,
            expected_state="nonce-c",
            expected_platform="youtube",
            expected_session_hash=hash_session_token("attacker-session-token"),
        )
    assert cross_session.value.code is ErrorCode.STATE_MISMATCH


def _make_csrf_app(cors_origins: str = "", frontend_url: str = "https://peach.club") -> TestClient:
    settings = make_settings(cors_origins=cors_origins, frontend_url=frontend_url, api_base_url=frontend_url)
    app = FastAPI()
    register_exception_handlers(app, SecurityHeaders(hsts=False))

    @app.get("/check")
    @app.post("/check")
    def check(request: Request, cookie_auth: bool = True) -> dict[str, bool]:
        verify_csrf(request, settings, auth_via_cookie=cookie_auth)
        return {"ok": True}

    return TestClient(app, raise_server_exceptions=False)


def test_csrf_allows_safe_methods_and_bearer_mutations() -> None:
    client = _make_csrf_app()
    assert client.get("/check").status_code == 200
    assert client.post("/check?cookie_auth=false").status_code == 200


def test_csrf_enforces_header_origin_and_sec_fetch_site_on_cookie_mutations() -> None:
    # Same-origin production: CORS_ORIGINS is empty, frontend_url is https://peach.club.
    client = _make_csrf_app(cors_origins="", frontend_url="https://peach.club")

    assert client.post("/check").status_code == 403
    assert client.post("/check", headers={CLIENT_HEADER_NAME: "wrong"}).status_code == 403
    assert (
        client.post(
            "/check",
            headers={CLIENT_HEADER_NAME: CLIENT_HEADER_VALUE, "Origin": "https://evil.example"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/check",
            headers={CLIENT_HEADER_NAME: CLIENT_HEADER_VALUE, "Sec-Fetch-Site": "cross-site"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/check",
            headers={
                CLIENT_HEADER_NAME: CLIENT_HEADER_VALUE,
                "Origin": "https://peach.club",
                "Sec-Fetch-Site": "same-origin",
            },
        ).status_code
        == 200
    )


async def test_rate_limiter_falls_back_to_in_memory_on_redis_error(monkeypatch: pytest.MonkeyPatch) -> None:
    class BrokenRedis:
        def register_script(self, _lua: str) -> object:
            async def _run(*_args: object, **_kwargs: object) -> object:
                raise RedisConnectionError("redis down")

            return _run

    clock = 100.0
    monkeypatch.setattr("app.core.rate_limit.time.monotonic", lambda: clock)
    monkeypatch.setattr("app.core.rate_limit.time.time", lambda: clock)

    limiter = RateLimiter(BrokenRedis())  # type: ignore[arg-type]
    assert (await limiter.hit("handles", "1.2.3.4", limit=2, window_seconds=60)).allowed is True
    assert (await limiter.hit("handles", "1.2.3.4", limit=2, window_seconds=60)).allowed is True
    blocked = await limiter.hit("handles", "1.2.3.4", limit=2, window_seconds=60)
    assert blocked.allowed is False
    assert blocked.retry_after >= 1

    clock = 170.0
    assert (await limiter.hit("handles", "1.2.3.4", limit=2, window_seconds=60)).allowed is True


async def test_in_memory_limiter_prunes_when_above_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    clock = 10.0
    monkeypatch.setattr("app.core.rate_limit.time.monotonic", lambda: clock)
    limiter = InMemoryWindowLimiter(max_keys=4)
    for i in range(6):
        await limiter.hit(f"k:{i}", limit=10, window_seconds=60)
    assert len(limiter._buckets) <= 4


def test_partial_token_enc_config_fails_startup() -> None:
    app = create_app(make_settings(token_enc_active_key_id="k1"))
    with pytest.raises(ValueError, match="TOKEN_ENC_KEYS"), TestClient(app):
        pass
