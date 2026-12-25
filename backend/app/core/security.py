"""Sessions, CSRF verification, and HMAC-signed OAuth state cookies (spec sections 7.4-7.6, plan D8)."""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import math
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

from fastapi import Request
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.core.redis import RedisCircuit

DAY_SECONDS = 24 * 3600
OAUTH_STATE_MAX_AGE_SECONDS = 600

SESSION_TTL_SECONDS = 30 * DAY_SECONDS  # without a visit
SESSION_MAX_AGE_SECONDS = 90 * DAY_SECONDS  # in total, however often the creator visits
# Renewed at most once a day. Not at half-life, as the spec says: Safari may cut our cookie to 7 days, and then a
# creator who visits every week would still be logged out.
SESSION_RENEW_AFTER_SECONDS = DAY_SECONDS
RECENT_LOGIN_SECONDS = 15 * 60  # needed before adding a way to log in, or turning on 2FA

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
    terms_version: str | None = None  # signup: the Terms the creator accepted
    consent: bool = False  # whether the platform was told to show its permissions page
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


def _read_signed_state(signed_token: str | None, secret_key: str) -> dict[str, Any]:
    """What we once signed. Nothing else is checked: it may have expired, or belong to another attempt."""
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
    return raw


def oauth_state_mode(signed_token: str | None, secret_key: str) -> OAuthMode:
    """What the creator was doing, so that an error can lead back there. Good for nothing else."""
    try:
        mode = _read_signed_state(signed_token, secret_key).get("mode")
    except AppError:
        return "login"
    return "signup" if mode == "signup" else "connect" if mode == "connect" else "login"


def verify_oauth_state(
    signed_token: str | None,
    secret_key: str,
    *,
    expected_state: str | None,
    expected_platform: str,
    expected_session_hash: str | None = None,
) -> OAuthStatePayload:
    """Verify cookie signature, expiry, OAuth state nonce, platform and connect-mode session binding."""
    raw = _read_signed_state(signed_token, secret_key)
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
    terms_version = raw.get("terms_version")
    return OAuthStatePayload(
        state=state,
        platform=platform,
        mode=mode,
        handle=handle if isinstance(handle, str) else None,
        lanes=lanes if isinstance(lanes, list) and all(isinstance(x, str) for x in lanes) else None,
        creator_id=creator_id if isinstance(creator_id, str) else None,
        session_hash=session_hash if isinstance(session_hash, str) else None,
        terms_version=terms_version if isinstance(terms_version, str) else None,
        consent=raw.get("consent") is True,
        exp=exp,
    )


def pkce_verifier(state: str, secret_key: str) -> str:
    """PKCE proof that the code was issued for this sign-in. Derived from the state, so it needn't be stored."""
    return _b64url_encode(hmac.new(secret_key.encode(), f"pkce:{state}".encode(), hashlib.sha256).digest())


def pkce_challenge(verifier: str) -> str:
    return _b64url_encode(hashlib.sha256(verifier.encode("ascii")).digest())


def hash_session_token(raw_token: str) -> str:
    """Return hex SHA-256 of the raw token; Redis never stores raw session tokens (spec section 7.5)."""
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


_SESSION_PREFIX = "pc:sess:"


def _session_key(token_hash: str) -> str:
    return _SESSION_PREFIX + token_hash


def _creator_sessions_key(creator_id: str) -> str:
    return f"pc:creator_sessions:{creator_id}"


@dataclass(frozen=True, slots=True)
class SessionData:
    creator_id: str
    created_at: str
    user_agent: str | None = None
    ip: str | None = None

    def age_seconds(self) -> float:
        """Infinite if the start time can't be read, so a damaged session counts as expired."""
        try:
            started = datetime.fromisoformat(self.created_at)
        except ValueError:
            return math.inf
        return (datetime.now(UTC) - started).total_seconds() if started.tzinfo else math.inf

    @property
    def is_recent(self) -> bool:
        return self.age_seconds() < RECENT_LOGIN_SECONDS

    def lifetime_seconds(self) -> int:
        """How long the session may still live from now without a visit; zero or less once it is over."""
        age = self.age_seconds()
        return 0 if math.isinf(age) else min(SESSION_TTL_SECONDS, int(SESSION_MAX_AGE_SECONDS - age))


# Note: these scripts name session keys they didn't receive in KEYS, which Redis Cluster forbids. Use a
# non-cluster Redis (ElastiCache "cluster mode disabled", with a replica), as docs/aws-checklist.md says.

# Sessions that ran out leave their hash in the creator's set. Each log-in clears those away.
_CREATE_SESSION_LUA = """
for _, h in ipairs(redis.call("SMEMBERS", KEYS[1])) do
    if redis.call("EXISTS", ARGV[1] .. h) == 0 then
        redis.call("SREM", KEYS[1], h)
    end
end
redis.call("SET", ARGV[1] .. ARGV[2], ARGV[3], "EX", ARGV[4])
redis.call("SADD", KEYS[1], ARGV[2])
redis.call("EXPIRE", KEYS[1], ARGV[4])
"""

_DELETE_ALL_SESSIONS_LUA = """
local hashes = redis.call("SMEMBERS", KEYS[1])
for _, h in ipairs(hashes) do
    redis.call("DEL", ARGV[1] .. h)
end
redis.call("DEL", KEYS[1])
return #hashes
"""


class SessionStore:
    """Server-side Redis sessions with SHA-256 token keys: 30 days after the last visit, 90 days in total.

    Every call goes through the shared :class:`RedisCircuit`: during an outage, lookups fail immediately with a
    ``RedisError`` (answered with "please try again", 503) instead of each waiting out the socket timeout.
    """

    def __init__(self, redis: Redis, circuit: RedisCircuit | None = None) -> None:
        self._redis = redis
        self._circuit = circuit or RedisCircuit()
        self._create_script = redis.register_script(_CREATE_SESSION_LUA)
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
            await self._create_script(
                keys=[creator_key], args=[_SESSION_PREFIX, token_hash, payload, SESSION_TTL_SECONDS]
            )
        return raw_token, data

    async def get(self, raw_token: str) -> tuple[SessionData, bool] | None:
        """The session, and whether it was just renewed (then the browser's cookie must be renewed too)."""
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
        lifetime = data.lifetime_seconds()
        if lifetime <= 0:
            return None  # Redis removes it on its own
        refreshed = False
        if isinstance(ttl, int) and 0 < ttl < lifetime - SESSION_RENEW_AFTER_SECONDS:
            creator_key = _creator_sessions_key(data.creator_id)
            with self._redis_call():
                async with self._redis.pipeline(transaction=True) as pipe:
                    pipe.expire(sess_key, lifetime)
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
            return int(await self._delete_all_script(keys=[creator_key], args=[_SESSION_PREFIX]))


def allowed_request_origins(settings: Settings) -> set[str]:
    origins: set[str] = set()
    for raw in (settings.frontend_url, settings.api_base_url, *settings.cors_origins):
        if not raw:
            continue
        parts = urlsplit(raw.strip())
        if parts.scheme and parts.netloc:
            origins.add(f"{parts.scheme.lower()}://{parts.netloc.lower()}")
    return origins


def is_from_our_site(request: Request, settings: Settings) -> bool:
    """Whether a click on our own pages led here. Unlike POSTs, page visits can be started by a link anywhere.

    Browsers send ``Sec-Fetch-Site``, which pages can't fake. ``same-site`` also covers other subdomains, such as a
    hacked blog, and browsers from before 2023 send nothing: in both cases the referrer must be ours. A missing
    referrer counts as foreign, because the other site decides whether one is sent.
    """
    fetch_site = request.headers.get("sec-fetch-site", "").lower()
    if fetch_site == "same-origin":
        return True
    if fetch_site not in {"", "same-site"}:
        return False
    parts = urlsplit(request.headers.get("referer", ""))
    return f"{parts.scheme}://{parts.netloc}".lower() in allowed_request_origins(settings)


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
