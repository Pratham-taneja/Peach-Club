"""Signing in and out, and two-factor authentication (docs/M5-DESIGN.md)."""

from __future__ import annotations

import uuid
from collections.abc import Awaitable, Callable, Iterator
from contextlib import contextmanager
from http import HTTPStatus
from typing import Annotated, get_args

import structlog
from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import RedirectResponse
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from app.core.cookies import OAUTH_COOKIE, PENDING_COOKIE, SESSION_COOKIE, clear_cookie, read_cookie, set_cookie
from app.core.errors import AppError, ErrorCode, error_responses
from app.core.rate_limit import client_ip_key, rate_limit_dependency
from app.core.security import (
    OAUTH_STATE_MAX_AGE_SECONDS,
    SESSION_TTL_SECONDS,
    OAuthMode,
    hash_session_token,
    is_from_our_site,
    oauth_state_mode,
    verify_csrf,
)
from app.modules.auth import leaving, oauth, service, two_factor
from app.modules.auth.context import PENDING_TTL_SECONDS, AuthContext, Caller, CurrentSession, auth_context
from app.modules.auth.deps import cookie_session, current_session, limit_creator_requests
from app.modules.auth.oauth import Next, Start
from app.modules.auth.schemas import (
    AccessLeft,
    ChooseAccount,
    DeleteCreator,
    Disconnect,
    EnterCode,
    NextPage,
    PendingAccount,
    PendingSignIn,
    ProvidersResponse,
    RecoveryCodes,
    TwoFactorSetup,
)
from app.modules.creators.models import Creator
from app.modules.social.providers.base import Platform

log = structlog.get_logger(__name__)

router = APIRouter(prefix="/auth", tags=["auth"])
two_factor_router = APIRouter(prefix="/me/two-factor", tags=["two-factor"])
leaving_router = APIRouter(prefix="/me", tags=["leaving"])


# Per address. One address can be a whole mobile network or an event's Wi-Fi, so these only stop floods.
START_LIMIT = 100
CALLBACK_LIMIT = 150
PENDING_IP_LIMIT = 300
PENDING_LIMIT = 30  # per unfinished sign-in; guessing 2FA codes has its own, much lower limit per creator


# --- Page visits: Google and Meta --------------------------------------------------------------------------------


def _platform(platform: str) -> Platform:
    try:
        return Platform(platform)
    except ValueError:
        raise AppError(ErrorCode.NOT_FOUND, "Not found.", HTTPStatus.NOT_FOUND) from None


OAuthPlatform = Annotated[Platform, Depends(_platform)]


async def _caller(request: Request) -> Caller:
    return Caller(
        session=await cookie_session(request),
        user_agent=request.headers.get("user-agent"),
        ip=request.client.host if request.client else None,
    )


async def _page(
    request: Request, scope: str, limit: int, mode: OAuthMode, step: Callable[[AuthContext], Awaitable[Next | Start]]
) -> RedirectResponse:
    """Run a step of the sign-in. People see these addresses in their browser, so any failure is a redirect to a page
    that explains it, never JSON."""
    result: Next | Start
    try:
        ctx = auth_context(request.app)
        allowed = await ctx.limiter.hit(scope, client_ip_key(request), limit=limit, window_seconds=60)
        if not allowed.allowed:
            raise AppError(ErrorCode.RATE_LIMITED, "Too many tries. Please wait a minute.")
        result = await step(ctx)
    except AppError as error:
        result = Next(oauth.error_page(error.code, mode))
    except (RedisError, SQLAlchemyError, OSError) as error:  # OSError: the database can't be reached
        log.error("sign_in_storage_unavailable", error_type=type(error).__name__)
        result = Next(oauth.error_page(ErrorCode.SERVICE_UNAVAILABLE, mode))
    except Exception as error:
        log.error("unhandled_exception", path=request.url.path, method=request.method, exc_info=error)
        result = Next(oauth.error_page(ErrorCode.INTERNAL_ERROR, mode))

    settings = request.app.state.settings
    if isinstance(result, Start):
        response = RedirectResponse(result.url, HTTPStatus.FOUND)
        set_cookie(response, OAUTH_COOKIE, result.state_cookie, settings, max_age=OAUTH_STATE_MAX_AGE_SECONDS)
    else:
        response = RedirectResponse(settings.frontend_url.rstrip("/") + result.page, HTTPStatus.FOUND)
        clear_cookie(response, OAUTH_COOKIE, settings)  # each attempt is good for one return
        _set_cookies(request, response, result)
    return response


def _set_cookies(request: Request, response: Response, result: Next) -> None:
    settings = request.app.state.settings
    if result.session is not None:
        set_cookie(response, SESSION_COOKIE, result.session, settings, max_age=SESSION_TTL_SECONDS)
        clear_cookie(response, PENDING_COOKIE, settings)
    if result.pending is not None:
        set_cookie(response, PENDING_COOKIE, result.pending, settings, max_age=PENDING_TTL_SECONDS)


@router.get(
    "/{platform}/start",
    summary="Go to Google or Meta to sign up, log in or connect an account",
    description=(
        "Open this as a page, not with fetch. `mode` is `signup`, `login` or `connect`. For `signup` also send "
        "`handle`, `lanes` (1 to 3, separated by commas) and `accept_terms=1`. Problems redirect to "
        "`/login/?error=<code>`, or `/welcome/?error=<code>` when connecting."
    ),
    status_code=302,
    response_class=RedirectResponse,
    responses=error_responses(404),
)
async def start(
    request: Request,
    platform: OAuthPlatform,
    *,
    mode: str = "login",
    handle: str = "",
    lanes: str = "",
    accept_terms: str = "",
) -> RedirectResponse:
    wanted: OAuthMode = "signup" if mode == "signup" else "connect" if mode == "connect" else "login"

    async def step(ctx: AuthContext) -> Start:
        if mode not in get_args(OAuthMode):
            raise AppError(ErrorCode.VALIDATION_ERROR, "Unknown mode.")
        # A link on another site must not sign someone up with a handle they didn't pick, "accept" the Terms for
        # them, or add an account.
        if wanted != "login" and not is_from_our_site(request, ctx.settings):
            raise AppError(ErrorCode.FORBIDDEN, "Please start from our own page.")
        return await oauth.begin(
            ctx,
            platform,
            wanted,
            handle=handle,
            lanes=[lane for lane in lanes.split(",") if lane],
            accept_terms=accept_terms == "1",
            caller=await _caller(request),
        )

    return await _page(request, "auth_start", START_LIMIT, wanted, step)


@router.get(
    "/{platform}/callback",
    summary="Where Google or Meta sends the creator back to",
    description="Logs in, signs up or connects, then redirects to a page of the site.",
    status_code=302,
    response_class=RedirectResponse,
    responses=error_responses(404),
)
async def callback(
    request: Request,
    platform: OAuthPlatform,
    state: str | None = None,
    code: str | None = None,
    error: str | None = None,
) -> RedirectResponse:
    async def step(ctx: AuthContext) -> Next | Start:
        return await oauth.complete(
            ctx,
            platform,
            state_cookie=read_cookie(request, OAUTH_COOKIE, ctx.settings),
            state=state,
            code=code,
            platform_error=error,
            caller=await _caller(request),
        )

    settings = request.app.state.settings
    mode = oauth_state_mode(read_cookie(request, OAUTH_COOKIE, settings), settings.secret_key.get_secret_value())
    return await _page(request, "auth_callback", CALLBACK_LIMIT, mode, step)


# --- JSON ---------------------------------------------------------------------------------------------------------


@router.get(
    "/providers",
    summary="Which sign-in platforms are available right now",
    description=(
        "The login page calls this on load. If it fails or times out, the page shows a maintenance message "
        "instead of starting an OAuth flow that would fail (plan failsafe F1)."
    ),
    response_model=ProvidersResponse,
    responses=error_responses(500),
)
async def get_providers(request: Request) -> ProvidersResponse:
    return await service.provider_availability(request.app.state.settings, request.app.state.flags)


def _pending_key(request: Request) -> str:
    token = read_cookie(request, PENDING_COOKIE, request.app.state.settings)
    return hash_session_token(token) if token else client_ip_key(request)


_pending_limits = [
    Depends(rate_limit_dependency("auth_pending_ip", limit=PENDING_IP_LIMIT, window_seconds=60)),
    Depends(rate_limit_dependency("auth_pending", limit=PENDING_LIMIT, window_seconds=60, key_fn=_pending_key)),
]


@router.get(
    "/pending",
    summary="What is left to do in an unfinished sign-in",
    response_model=PendingSignIn,
    responses=error_responses(401, 429, 500, 503),
    dependencies=_pending_limits,
)
async def get_pending(request: Request) -> PendingSignIn:
    ctx = auth_context(request.app)
    attempt = await oauth.waiting(ctx, read_cookie(request, PENDING_COOKIE, ctx.settings))
    shown = attempt.accounts if attempt.step == "account" else []
    return PendingSignIn(
        step=attempt.step,
        platform=attempt.platform,
        mode=attempt.mode,
        accounts=[PendingAccount(id=account.id, username=account.username) for account in shown],
    )


@router.delete(
    "/pending",
    summary="Give up an unfinished sign-in",
    description="Unlike `/auth/logout`, this keeps the session of a creator who was connecting another account.",
    status_code=204,
    responses=error_responses(403, 429, 500, 503),
    dependencies=_pending_limits,
)
async def give_up_pending(request: Request, response: Response) -> None:
    ctx = auth_context(request.app)
    verify_csrf(request, ctx.settings, auth_via_cookie=True)
    await oauth.forget(ctx, read_cookie(request, PENDING_COOKIE, ctx.settings))
    clear_cookie(response, PENDING_COOKIE, ctx.settings)


@router.post(
    "/pending/account",
    summary="Choose which of the shared Instagram accounts to use",
    response_model=NextPage,
    responses=error_responses(400, 401, 403, 404, 409, 422, 429, 500, 503),
    dependencies=_pending_limits,
)
async def choose_account(request: Request, response: Response, body: ChooseAccount) -> NextPage:
    ctx = auth_context(request.app)
    verify_csrf(request, ctx.settings, auth_via_cookie=True)
    token = read_cookie(request, PENDING_COOKIE, ctx.settings)
    result = await oauth.choose_account(ctx, token, body.account_id, await _caller(request))
    return _next_page(request, response, result)


@router.post(
    "/pending/two-factor",
    summary="Finish logging in with a 6-digit or recovery code",
    response_model=NextPage,
    responses=error_responses(400, 401, 403, 404, 409, 422, 429, 500, 503),
    dependencies=_pending_limits,
)
async def enter_code(request: Request, response: Response, body: EnterCode) -> NextPage:
    ctx = auth_context(request.app)
    verify_csrf(request, ctx.settings, auth_via_cookie=True)
    token = read_cookie(request, PENDING_COOKIE, ctx.settings)
    result = await oauth.enter_code(ctx, token, body.code, await _caller(request))
    return _next_page(request, response, result)


def _next_page(request: Request, response: Response, result: Next) -> NextPage:
    if result.pending is None:
        clear_cookie(response, PENDING_COOKIE, request.app.state.settings)
    _set_cookies(request, response, result)
    return NextPage(next=result.page)


@contextmanager
def _carry_on() -> Iterator[None]:
    """Still clear the cookies while Redis is down: on a shared computer that is what counts."""
    try:
        yield
    except (RedisError, AppError) as error:
        log.error("logout_incomplete", error_type=type(error).__name__)


@router.post(
    "/logout",
    summary="Log out on this device",
    status_code=204,
    responses=error_responses(403, 500),
)
async def log_out(request: Request) -> Response:
    settings = request.app.state.settings
    verify_csrf(request, settings, auth_via_cookie=True)
    session = read_cookie(request, SESSION_COOKIE, settings)
    pending = read_cookie(request, PENDING_COOKIE, settings)
    if session and request.app.state.sessions is not None:
        with _carry_on():
            await request.app.state.sessions.delete(session)
    if pending:
        with _carry_on():
            await auth_context(request.app).pending.delete(hash_session_token(pending))
    response = Response(status_code=HTTPStatus.NO_CONTENT)
    for name in (SESSION_COOKIE, PENDING_COOKIE, OAUTH_COOKIE):
        clear_cookie(response, name, settings)
    return response


# --- Two-factor authentication ------------------------------------------------------------------------------------

CurrentCreator = Annotated[Creator, Depends(limit_creator_requests)]
Session = Annotated[CurrentSession, Depends(current_session)]
_errors = error_responses(400, 401, 403, 409, 422, 429, 500, 503)


@two_factor_router.post(
    "/setup",
    summary="Start turning 2FA on: get a setup key",
    description="Needs a log-in from the last 15 minutes. Nothing changes until `/confirm`.",
    response_model=TwoFactorSetup,
    responses=_errors,
)
async def begin_setup(
    request: Request, response: Response, creator: CurrentCreator, session: Session
) -> TwoFactorSetup:
    setup = await two_factor.begin_setup(auth_context(request.app), creator.id, creator.handle, session)
    return TwoFactorSetup(secret=setup.secret, uri=setup.uri)


@two_factor_router.post(
    "/confirm",
    summary="Turn 2FA on with the first code from the app",
    description="Returns the recovery codes, once. All other devices are logged out.",
    response_model=RecoveryCodes,
    responses=_errors,
)
async def confirm_setup(
    request: Request, response: Response, body: EnterCode, creator: CurrentCreator, session: Session
) -> RecoveryCodes:
    ctx = auth_context(request.app)
    turned_on = await two_factor.confirm_setup(ctx, creator.id, session, body.code, await _caller(request))
    set_cookie(response, SESSION_COOKIE, turned_on.session, ctx.settings, max_age=SESSION_TTL_SECONDS)
    return RecoveryCodes(recovery_codes=turned_on.recovery_codes)


@two_factor_router.post(
    "/disable",
    summary="Turn 2FA off (needs a 6-digit or recovery code)",
    status_code=204,
    responses=_errors,
)
async def disable(request: Request, body: EnterCode, creator: CurrentCreator) -> None:
    await two_factor.turn_off(auth_context(request.app), creator.id, body.code)


@two_factor_router.post(
    "/recovery-codes",
    summary="Replace the recovery codes (needs a 6-digit or recovery code)",
    response_model=RecoveryCodes,
    responses=_errors,
)
async def replace_recovery_codes(request: Request, body: EnterCode, creator: CurrentCreator) -> RecoveryCodes:
    codes = await two_factor.replace_recovery_codes(auth_context(request.app), creator.id, body.code)
    return RecoveryCodes(recovery_codes=codes)


# --- Leaving ------------------------------------------------------------------------------------------------------


@leaving_router.post(
    "/social-accounts/{account_id}/disconnect",
    summary="Disconnect an account and have its data erased",
    description=(
        "Needs a log-in from the last 15 minutes. Our access ends at once; the numbers are erased within 7 days, "
        "unless the account is connected again before. The only account can't be disconnected (`last_account`)."
    ),
    response_model=AccessLeft,
    responses=error_responses(400, 401, 403, 404, 409, 422, 429, 500, 503),
)
async def disconnect(
    request: Request, account_id: uuid.UUID, body: Disconnect, creator: CurrentCreator, session: Session
) -> AccessLeft:
    ctx = auth_context(request.app)
    return AccessLeft(access_left=await leaving.disconnect(ctx, creator.id, account_id, session, body.code))


@leaving_router.post(
    "/delete",
    summary="Delete the creator account and everything in it",
    description=(
        "Needs a log-in from the last 15 minutes and the typed handle. All devices are logged out at once, and "
        "everything is erased within 7 days."
    ),
    response_model=AccessLeft,
    responses=_errors,
)
async def delete_creator(
    request: Request, response: Response, body: DeleteCreator, creator: CurrentCreator, session: Session
) -> AccessLeft:
    ctx = auth_context(request.app)
    left = await leaving.delete_creator(ctx, creator, body.handle, session, body.code)
    clear_cookie(response, SESSION_COOKIE, ctx.settings)
    return AccessLeft(access_left=left)
