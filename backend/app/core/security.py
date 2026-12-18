"""Sessions, CSRF verification, and HMAC-signed OAuth state cookies (spec sections 7.4-7.6, plan D8)."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import secrets
import time
import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from http import HTTPStatus
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import Request, Response
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.core.redis import RedisCircuit

OAUTH_STATE_COOKIE = "pc_oauth"
OAUTH_STATE_MAX_AGE_SECONDS = 600
OAUTH_COOKIE_PATH = "/api/v1/auth"

SESSION_COOKIE = "pc_session"
SESSION_TTL_SECONDS = 30 * 24 * 3600
SESSION_REFRESH_THRESHOLD_SECONDS = SESSION_TTL_SECONDS // 2

CLIENT_HEADER_NAME = "X-PeachClub-Client"
CLIENT_HEADER_VALUE = "web"
_SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_ALLOWED_SEC_FETCH_SITES = frozenset({"same-origin", "same-site"})

OAuthMode = Literal["signup", "login", "connect"]


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode("ascii")


def _b64url_decode(value: str) -> bytes:
    padding = "=" * (-len(value) % 4)
    return base64.urlsafe_b64decode(value + padding)


@dataclass(frozen=True, slots=True)
class OAuthStatePayload:
    state: str
    platform: str
    mode: OAuthMode
    handle: str | None = None
    lanes: list[str] | None = None
    creator_id: str | None = None
    # Plan section 6: in `connect` mode, bind a hash of the active session token so state can't cross sessions.
    session_hash: str | None = None
    exp: int = 0


def sign_oauth_state(
    payload: OAuthStatePayload,
    secret_key: str,
    *,
    ttl_seconds: int = OAUTH_STATE_MAX_AGE_SECONDS,
) -> str:
    """Create an HMAC-SHA256 signed OAuth state token using stdlib primitives (decision D8)."""
    exp = payload.exp or (int(time.time()) + ttl_seconds)
    body = asdict(payload)
    body["exp"] = exp
    encoded = _b64url_encode(json.dumps(body, separators=(",", ":"), sort_keys=True).encode("utf-8"))
    sig = hmac.new(secret_key.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).digest()
    return f"{encoded}.{_b64url_encode(sig)}"


def verify_oauth_state(
    signed_token: str | None,
    secret_key: str,
    *,
    expected_state: str | None,
    expected_platform: str,
    expected_session_hash: str | None = None,
) -> OAuthStatePayload:
    """Verify cookie signature, expiry, OAuth state nonce, platform and connect-mode session binding."""
    if not signed_token:
        raise AppError(ErrorCode.SESSION_EXPIRED, "Your sign-in session expired. Please try again.")
    if not signed_token.isascii():
        # A tampered cookie with non-ASCII bytes must be a clean 400, not a UnicodeEncodeError (500) below.
        raise AppError(ErrorCode.STATE_MISMATCH, "Invalid sign-in state. Please try again.")

    parts = signed_token.split(".", 1)
    if len(parts) != 2:
        raise AppError(ErrorCode.STATE_MISMATCH, "Invalid sign-in state. Please try again.")
    encoded, b64_sig = parts

    try:
        provided_sig = _b64url_decode(b64_sig)
    except (binascii.Error, ValueError):
        raise AppError(ErrorCode.STATE_MISMATCH, "Invalid sign-in state. Please try again.") from None

    expected_sig = hmac.new(secret_key.encode("utf-8"), encoded.encode("ascii"), hashlib.sha256).digest()
    if not hmac.compare_digest(provided_sig, expected_sig):
        raise AppError(ErrorCode.STATE_MISMATCH, "Invalid sign-in state. Please try again.")

    try:
        raw: Any = json.loads(_b64url_decode(encoded).decode("utf-8"))
    except (binascii.Error, UnicodeDecodeError, json.JSONDecodeError):
        raise AppError(ErrorCode.STATE_MISMATCH, "Invalid sign-in state. Please try again.") from None

    if not isinstance(raw, dict):
        raise AppError(ErrorCode.STATE_MISMATCH, "Invalid sign-in state. Please try again.")

    exp = raw.get("exp")
    if isinstance(exp, bool) or not isinstance(exp, int) or exp < int(time.time()):
        raise AppError(ErrorCode.SESSION_EXPIRED, "Your sign-in session expired. Please try again.")

    state = raw.get("state")
    platform = raw.get("platform")
    mode = raw.get("mode")
    if (
        not isinstance(state, str)
        or not expected_state
        or not hmac.compare_digest(state.encode("utf-8"), expected_state.encode("utf-8"))
        or platform != expected_platform
        or mode not in ("signup", "login", "connect")
    ):
        raise AppError(ErrorCode.STATE_MISMATCH, "Invalid sign-in state. Please try again.")

    session_hash = raw.get("session_hash")
    if mode == "connect" and (
        not isinstance(session_hash, str)
        or not expected_session_hash
        or not hmac.compare_digest(session_hash.encode("utf-8"), expected_session_hash.encode("utf-8"))
    ):
        raise AppError(ErrorCode.STATE_MISMATCH, "Invalid sign-in state. Please try again.")

    lanes = raw.get("lanes")
    handle = raw.get("handle")
    creator_id = raw.get("creator_id")
    return OAuthStatePayload(
        state=state,
        platform=platform,
        mode=mode,
        handle=handle if isinstance(handle, str) else None,
        lanes=lanes if isinstance(lanes, list) and all(isinstance(x, str) for x in lanes) else None,
        creator_id=creator_id if isinstance(creator_id, str) else None,
        session_hash=session_hash if isinstance(session_hash, str) else None,
        exp=exp,
    )


def set_oauth_cookie(response: Response, signed_value: str, settings: Settings) -> None:
    response.set_cookie(
        key=OAUTH_STATE_COOKIE,
        value=signed_value,
        max_age=OAUTH_STATE_MAX_AGE_SECONDS,
        path=OAUTH_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=not settings.is_development,
    )


def clear_oauth_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=OAUTH_STATE_COOKIE,
        path=OAUTH_COOKIE_PATH,
        httponly=True,
        samesite="lax",
        secure=not settings.is_development,
    )


def hash_session_token(raw_token: str) -> str:
    """Return hex SHA-256 of the raw token; Redis never stores raw session tokens (spec section 7.5)."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _session_key(token_hash: str) -> str:
    return f"pc:sess:{token_hash}"


def _creator_sessions_key(creator_id: str) -> str:
    return f"pc:creator_sessions:{creator_id}"


@dataclass(frozen=True, slots=True)
class SessionData:
    creator_id: str
    created_at: str
    user_agent: str | None = None
    ip: str | None = None


# Note: this script names session keys it didn't receive in KEYS, which Redis Cluster forbids. Use a
# non-cluster Redis (ElastiCache "cluster mode disabled", with a replica), as docs/aws-checklist.md says.
_DELETE_ALL_SESSIONS_LUA = """
local hashes = redis.call("SMEMBERS", KEYS[1])
for _, h in ipairs(hashes) do
    redis.call("DEL", ARGV[1] .. h)
end
redis.call("DEL", KEYS[1])
return #hashes
"""


class SessionStore:
    """Server-side Redis sessions with SHA-256 token keys and 30-day sliding expiry.

    Every call goes through the shared :class:`RedisCircuit`: during an outage, lookups fail immediately with a
    ``RedisError`` (which ``current_creator`` turns into "please log in again") instead of each waiting out the
    socket timeout.
    """

    def __init__(self, redis: Redis, circuit: RedisCircuit | None = None) -> None:
        self._redis = redis
        self._circuit = circuit or RedisCircuit()
        self._delete_all_script = redis.register_script(_DELETE_ALL_SESSIONS_LUA)

    @contextmanager
    def _redis_call(self) -> Iterator[None]:
        self._circuit.check()
        try:
            yield
        except RedisError:
            self._circuit.record_failure()
            raise

    async def create(
        self,
        creator_id: uuid.UUID,
        *,
        user_agent: str | None = None,
        ip: str | None = None,
    ) -> tuple[str, SessionData]:
        raw_token = secrets.token_urlsafe(32)
        token_hash = hash_session_token(raw_token)
        data = SessionData(
            creator_id=str(creator_id),
            created_at=datetime.now(UTC).isoformat(),
            user_agent=user_agent[:256] if user_agent else None,
            ip=ip,
        )
        payload = json.dumps(asdict(data), separators=(",", ":"))
        creator_key = _creator_sessions_key(data.creator_id)
        with self._redis_call():
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.set(_session_key(token_hash), payload, ex=SESSION_TTL_SECONDS)
                pipe.sadd(creator_key, token_hash)
                pipe.expire(creator_key, SESSION_TTL_SECONDS)
                await pipe.execute()
        return raw_token, data

    async def get(self, raw_token: str) -> tuple[SessionData, bool] | None:
        token_hash = hash_session_token(raw_token)
        sess_key = _session_key(token_hash)
        with self._redis_call():
            async with self._redis.pipeline(transaction=False) as pipe:
                pipe.get(sess_key)
                pipe.ttl(sess_key)
                raw_payload, ttl = await pipe.execute()

        if not isinstance(raw_payload, str):
            return None
        try:
            parsed: Any = json.loads(raw_payload)
        except json.JSONDecodeError:
            return None
        if not isinstance(parsed, dict) or not isinstance(parsed.get("creator_id"), str):
            return None

        data = SessionData(
            creator_id=parsed["creator_id"],
            created_at=str(parsed.get("created_at", "")),
            user_agent=parsed.get("user_agent") if isinstance(parsed.get("user_agent"), str) else None,
            ip=parsed.get("ip") if isinstance(parsed.get("ip"), str) else None,
        )
        refreshed = False
        if isinstance(ttl, int) and 0 < ttl < SESSION_REFRESH_THRESHOLD_SECONDS:
            creator_key = _creator_sessions_key(data.creator_id)
            with self._redis_call():
                async with self._redis.pipeline(transaction=True) as pipe:
                    pipe.expire(sess_key, SESSION_TTL_SECONDS)
                    pipe.expire(creator_key, SESSION_TTL_SECONDS)
                    await pipe.execute()
            refreshed = True
        return data, refreshed

    async def delete(self, raw_token: str) -> None:
        token_hash = hash_session_token(raw_token)
        sess_key = _session_key(token_hash)
        with self._redis_call():
            raw_payload = await self._redis.get(sess_key)
        creator_id: str | None = None
        if isinstance(raw_payload, str):
            try:
                parsed: Any = json.loads(raw_payload)
                if isinstance(parsed, dict) and isinstance(parsed.get("creator_id"), str):
                    creator_id = parsed["creator_id"]
            except json.JSONDecodeError:
                pass
        with self._redis_call():
            async with self._redis.pipeline(transaction=True) as pipe:
                pipe.delete(sess_key)
                if creator_id is not None:
                    pipe.srem(_creator_sessions_key(creator_id), token_hash)
                await pipe.execute()

    async def delete_all_for_creator(self, creator_id: uuid.UUID) -> int:
        creator_key = _creator_sessions_key(str(creator_id))
        with self._redis_call():
            return int(await self._delete_all_script(keys=[creator_key], args=["pc:sess:"]))


def set_session_cookie(response: Response, raw_token: str, settings: Settings) -> None:
    response.set_cookie(
        key=SESSION_COOKIE,
        value=raw_token,
        max_age=SESSION_TTL_SECONDS,
        path="/",
        httponly=True,
        samesite="lax",
        secure=not settings.is_development,
    )


def clear_session_cookie(response: Response, settings: Settings) -> None:
    response.delete_cookie(
        key=SESSION_COOKIE,
        path="/",
        httponly=True,
        samesite="lax",
        secure=not settings.is_development,
    )


def allowed_request_origins(settings: Settings) -> set[str]:
    origins: set[str] = set()
    for raw in (settings.frontend_url, settings.api_base_url, *settings.cors_origins):
        if not raw:
            continue
        parts = urlsplit(raw.strip())
        if parts.scheme and parts.netloc:
            origins.add(f"{parts.scheme.lower()}://{parts.netloc.lower()}")
    return origins


def verify_csrf(request: Request, settings: Settings, *, auth_via_cookie: bool) -> None:
    """Verify custom header, Origin and Sec-Fetch-Site on cookie-authenticated mutations (spec 7.6, plan 6)."""
    if request.method.upper() in _SAFE_METHODS or not auth_via_cookie:
        return

    if request.headers.get(CLIENT_HEADER_NAME) != CLIENT_HEADER_VALUE:
        raise AppError(ErrorCode.FORBIDDEN, "CSRF validation failed.", HTTPStatus.FORBIDDEN)

    origin = request.headers.get("origin")
    if origin is not None:
        parts = urlsplit(origin.strip())
        normalized = f"{parts.scheme.lower()}://{parts.netloc.lower()}" if parts.scheme and parts.netloc else ""
        if normalized not in allowed_request_origins(settings):
            raise AppError(ErrorCode.FORBIDDEN, "CSRF validation failed.", HTTPStatus.FORBIDDEN)

    sec_fetch_site = request.headers.get("sec-fetch-site")
    if sec_fetch_site is not None and sec_fetch_site.lower() not in _ALLOWED_SEC_FETCH_SITES:
        raise AppError(ErrorCode.FORBIDDEN, "CSRF validation failed.", HTTPStatus.FORBIDDEN)
