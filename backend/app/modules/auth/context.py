"""What the sign-in services need, gathered once per request so that they never touch ``Request`` (rule 7)."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field

from fastapi import FastAPI
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.core.config import Settings
from app.core.crypto import TokenCipher
from app.core.errors import AppError, ErrorCode
from app.core.flags import FlagSource
from app.core.rate_limit import RateLimiter
from app.core.sealed_store import SealedStore
from app.core.security import SessionData, SessionStore, hash_session_token
from app.modules.social.providers.base import Platform, SocialProvider

PENDING_TTL_SECONDS = 5 * 60
SETUP_TTL_SECONDS = 10 * 60


@dataclass(frozen=True, slots=True)
class AuthContext:
    settings: Settings
    flags: FlagSource
    providers: Mapping[Platform, SocialProvider]
    db: async_sessionmaker[AsyncSession]
    """Open a session per step and close it before calling a platform, so slow platforms never hold connections."""
    sessions: SessionStore
    limiter: RateLimiter
    cipher: TokenCipher
    pending: SealedStore  # sign-ins that need one more step
    setups: SealedStore  # 2FA secrets not yet confirmed

    @property
    def secret_key(self) -> str:
        return self.settings.secret_key.get_secret_value()


def auth_context(app: FastAPI) -> AuthContext:
    state = app.state
    if state.db is None or state.redis is None or state.sessions is None or state.cipher is None:
        # Development without a database, Redis or encryption keys. Other environments refuse to start like this.
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE, "Sign-in is temporarily unavailable.", 503)
    return AuthContext(
        settings=state.settings,
        flags=state.flags,
        providers=state.providers,
        db=state.db.sessionmaker,
        sessions=state.sessions,
        limiter=state.rate_limiter,
        cipher=state.cipher,
        pending=SealedStore(
            state.redis, state.redis_circuit, state.cipher, prefix="pc:pending", ttl_seconds=PENDING_TTL_SECONDS
        ),
        setups=SealedStore(
            state.redis, state.redis_circuit, state.cipher, prefix="pc:2fa_setup", ttl_seconds=SETUP_TTL_SECONDS
        ),
    )


@dataclass(frozen=True, slots=True)
class CurrentSession:
    """The caller's session, if any."""

    token: str = field(repr=False)
    data: SessionData

    @property
    def hash(self) -> str:
        return hash_session_token(self.token)


@dataclass(frozen=True, slots=True)
class Caller:
    """The browser asking: its session if it has one, and where it is."""

    session: CurrentSession | None
    user_agent: str | None
    ip: str | None
