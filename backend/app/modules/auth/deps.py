"""Authentication and rate-limit dependencies for creator routes (spec sections 7.5, 7.6, 8.1)."""

from __future__ import annotations

import uuid
from http import HTTPStatus
from typing import Annotated

import structlog
from fastapi import Depends, Request, Response
from redis.exceptions import RedisError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.cookies import SESSION_COOKIE, read_cookie, set_cookie
from app.core.errors import AppError, ErrorCode
from app.core.rate_limit import get_rate_limiter
from app.core.security import SessionStore, verify_csrf
from app.db.session import get_session
from app.modules.auth.context import CurrentSession
from app.modules.creators.models import Creator

log = structlog.get_logger(__name__)


def extract_session_token(request: Request) -> tuple[str, bool]:
    """Return ``(raw_token, auth_via_cookie)`` from Bearer header or ``pc_session`` cookie."""
    auth_header = request.headers.get("authorization")
    if auth_header is not None:
        scheme, _, token = auth_header.partition(" ")
        if scheme.lower() != "bearer" or not token.strip():
            raise AppError(ErrorCode.NOT_AUTHENTICATED, "Please log in.", HTTPStatus.UNAUTHORIZED)
        return token.strip(), False

    cookie_token = read_cookie(request, SESSION_COOKIE, request.app.state.settings)
    if cookie_token:
        return cookie_token, True

    raise AppError(ErrorCode.NOT_AUTHENTICATED, "Please log in.", HTTPStatus.UNAUTHORIZED)


async def current_creator(
    request: Request,
    response: Response,
    db: Annotated[AsyncSession, Depends(get_session)],
) -> Creator:
    """Authenticate the caller via cookie or Bearer token, verify CSRF on mutations, and load active Creator."""
    settings: Settings = request.app.state.settings
    raw_token, auth_via_cookie = extract_session_token(request)
    verify_csrf(request, settings, auth_via_cookie=auth_via_cookie)

    sessions: SessionStore | None = getattr(request.app.state, "sessions", None)
    if sessions is None:
        raise AppError(ErrorCode.NOT_AUTHENTICATED, "Please log in.", HTTPStatus.UNAUTHORIZED)

    try:
        loaded = await sessions.get(raw_token)
    except RedisError as exc:
        # Plan failsafe F4: Redis outage must fail gracefully to re-login, never 500.
        log.warning("session_store_unavailable", error_type=type(exc).__name__)
        raise AppError(ErrorCode.NOT_AUTHENTICATED, "Please log in again.", HTTPStatus.UNAUTHORIZED) from None

    if loaded is None:
        raise AppError(ErrorCode.NOT_AUTHENTICATED, "Please log in.", HTTPStatus.UNAUTHORIZED)

    session_data, refreshed = loaded
    try:
        creator_uuid = uuid.UUID(session_data.creator_id)
    except ValueError:
        raise AppError(ErrorCode.NOT_AUTHENTICATED, "Please log in.", HTTPStatus.UNAUTHORIZED) from None

    creator = await db.get(Creator, creator_uuid)
    if creator is None:
        raise AppError(ErrorCode.NOT_AUTHENTICATED, "Please log in.", HTTPStatus.UNAUTHORIZED)
    if creator.status != "active":
        raise AppError(ErrorCode.FORBIDDEN, "Your account is not active.", HTTPStatus.FORBIDDEN)

    # Give the connection back: the endpoint may open its own session, and a request must never hold two. (With all
    # requests waiting for a second one, the pool would be stuck.) The creator stays readable, but is detached.
    await db.close()

    if refreshed and auth_via_cookie:
        set_cookie(response, SESSION_COOKIE, raw_token, settings, max_age=session_data.lifetime_seconds())

    request.state.session_token = raw_token
    request.state.session_data = session_data
    request.state.auth_via_cookie = auth_via_cookie
    return creator


async def cookie_session(request: Request) -> CurrentSession | None:
    """The browser's session if it has a valid one, for pages that work without. Raises ``RedisError``."""
    token = read_cookie(request, SESSION_COOKIE, request.app.state.settings)
    sessions: SessionStore | None = request.app.state.sessions
    loaded = await sessions.get(token) if token and sessions is not None else None
    return CurrentSession(token, loaded[0]) if token and loaded else None


async def limit_creator_requests(
    request: Request,
    creator: Annotated[Creator, Depends(current_creator)],
) -> Creator:
    """Enforce the default 120/min per-creator rate limit on authenticated endpoints (spec section 8.1)."""
    limiter = get_rate_limiter(request)
    result = await limiter.hit("creator_api", str(creator.id), limit=120, window_seconds=60)
    if not result.allowed:
        raise AppError(
            ErrorCode.RATE_LIMITED,
            "Too many requests. Please slow down.",
            HTTPStatus.TOO_MANY_REQUESTS,
            headers={"Retry-After": str(result.retry_after)},
        )
    return creator


async def current_session(
    request: Request, _creator: Annotated[Creator, Depends(limit_creator_requests)]
) -> CurrentSession:
    return CurrentSession(request.state.session_token, request.state.session_data)
