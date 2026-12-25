"""Signing up, logging in and connecting accounts (docs/M5-DESIGN.md section 3).

``begin`` sends the creator to Google or Meta; ``complete`` handles their return. ``complete`` may need one more
step (which Instagram account, or a 2FA code). The rest then waits, encrypted, in ``ctx.pending``, and
``choose_account`` or ``enter_code`` finishes it.

No database connection is held while a platform is being called.
"""

from __future__ import annotations

import asyncio
import secrets
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime
from http import HTTPStatus
from typing import Literal
from urllib.parse import urlencode

import structlog
from pydantic import BaseModel, Field, ValidationError

from app.core.errors import AppError, ErrorCode
from app.core.security import (
    OAuthMode,
    OAuthStatePayload,
    hash_session_token,
    pkce_challenge,
    pkce_verifier,
    sign_oauth_state,
    verify_oauth_state,
)
from app.modules.auth import accounts, two_factor
from app.modules.auth.accounts import AccountTakenError, HandleTakenError, KnownAccount
from app.modules.auth.context import AuthContext, Caller
from app.modules.auth.models import CreatorTwoFactor
from app.modules.creators import rules
from app.modules.creators import service as creators
from app.modules.creators.models import Creator
from app.modules.social.providers.base import (
    Account,
    ErrorKind,
    Platform,
    Profile,
    ProviderError,
    SocialProvider,
    TokenSet,
)

log = structlog.get_logger(__name__)

PLATFORM_BUDGET_SECONDS = 20.0  # for all calls of one sign-in together: nobody waits longer on a blank page
_CANCELLED = frozenset({"access_denied", "user_denied"})

LOGIN_PAGE = "/login/"
WELCOME_PAGE = "/welcome/"


@dataclass(frozen=True, slots=True)
class Start:
    url: str  # of Google or Meta
    state_cookie: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class Next:
    """Where the browser goes on our site, and the cookies to set on the way."""

    page: str
    session: str | None = field(default=None, repr=False)
    pending: str | None = field(default=None, repr=False)


class _Tokens(BaseModel):
    access_token: str = Field(repr=False)
    refresh_token: str | None = Field(repr=False)
    expires_at: datetime | None
    refreshed_at: datetime | None
    scopes: tuple[str, ...] | None

    @classmethod
    def pack(cls, tokens: TokenSet) -> _Tokens:
        return cls(
            access_token=tokens.access_token,
            refresh_token=tokens.refresh_token,
            expires_at=tokens.expires_at,
            refreshed_at=tokens.refreshed_at,
            scopes=tokens.scopes,
        )

    def unpack(self) -> TokenSet:
        return TokenSet(
            self.access_token,
            expires_at=self.expires_at,
            refresh_token=self.refresh_token,
            refreshed_at=self.refreshed_at,
            scopes=self.scopes,
        )


class SharedAccount(BaseModel):
    id: str
    username: str | None


class Attempt(BaseModel):
    """One sign-in after the platform said yes. Stored encrypted while it waits for another step."""

    step: Literal["account", "code"] = "account"
    platform: Platform
    mode: OAuthMode
    handle: str | None
    lanes: list[str]
    terms_version: str | None
    consent: bool
    session_hash: str | None  # connect: the session that started it
    tokens: _Tokens
    accounts: list[SharedAccount]
    # Step "code" only:
    platform_user_id: str | None = None
    creator_id: uuid.UUID | None = None


class ConsentNeededError(Exception):
    """A returning creator whose stored Google token no longer works: Google must show its permissions page once."""


# --- Start ------------------------------------------------------------------------------------------------------


async def begin(
    ctx: AuthContext,
    platform: Platform,
    mode: OAuthMode,
    *,
    handle: str = "",
    lanes: list[str] | None = None,
    accept_terms: bool = False,
    caller: Caller,
    consent: bool = False,
) -> Start:
    provider = await _open_provider(ctx, platform, mode)
    state = secrets.token_urlsafe(32)
    payload = OAuthStatePayload(state=state, platform=platform, mode=mode, consent=consent or mode != "login")
    if mode == "signup":
        if not accept_terms:
            raise AppError(ErrorCode.TERMS_REQUIRED, "Please confirm you're 18 or older and accept the Terms.")
        chosen = rules.check_handle(handle, ctx.settings)
        picked = rules.check_lanes(lanes or [], ctx.settings)
        async with ctx.db() as db:
            if await creators.handle_exists(db, chosen):
                raise _handle_taken()
        payload = OAuthStatePayload(
            state=state,
            platform=platform,
            mode=mode,
            handle=chosen,
            lanes=picked,
            terms_version=ctx.settings.terms_version,
            consent=True,
        )
    elif mode == "connect":
        # A connected account is one more way to log in, so an old (perhaps stolen) session isn't enough.
        session = caller.session
        if session is None or not session.data.is_recent:
            raise AppError(ErrorCode.LOGIN_AGAIN, "Please log in again before connecting an account.")
        payload = OAuthStatePayload(state=state, platform=platform, mode=mode, session_hash=session.hash, consent=True)
    url = provider.authorize_url(
        state, challenge=pkce_challenge(pkce_verifier(state, ctx.secret_key)), consent=payload.consent
    )
    return Start(url, sign_oauth_state(payload, ctx.secret_key))


async def _open_provider(ctx: AuthContext, platform: Platform, mode: OAuthMode) -> SocialProvider:
    """The kill switches (plan F3), checked on the way out and again on the way back."""
    flags = await ctx.flags.get()
    enabled = flags.instagram_enabled if platform is Platform.INSTAGRAM else flags.youtube_enabled
    provider = ctx.providers.get(platform)
    if provider is None or not enabled:
        raise AppError(ErrorCode.PLATFORM_UNAVAILABLE, "This platform is paused right now. Please try again later.")
    if mode == "signup" and not flags.signups_enabled:
        raise AppError(ErrorCode.SIGNUPS_PAUSED, "Sign-ups are paused right now. Please try again later.")
    return provider


# --- Return -----------------------------------------------------------------------------------------------------


async def complete(
    ctx: AuthContext,
    platform: Platform,
    *,
    state_cookie: str | None,
    state: str | None,
    code: str | None,
    platform_error: str | None,
    caller: Caller,
) -> Next | Start:
    payload = verify_oauth_state(
        state_cookie,
        ctx.secret_key,
        expected_state=state,
        expected_platform=platform,
        expected_session_hash=caller.session.hash if caller.session else None,
    )
    try:
        if platform_error in _CANCELLED:
            raise AppError(ErrorCode.ACCESS_DENIED, "You cancelled the sign-in.")
        if platform_error or not code:
            log.warning("oauth_no_code", platform=platform.value)
            raise _connect_failed()
        return await _complete(ctx, platform, payload, code, caller)
    except ConsentNeededError:
        return await begin(ctx, platform, "login", caller=caller, consent=True)
    except AppError as error:
        log.info("oauth_refused", platform=platform.value, mode=payload.mode, code=error.code.value)
        return Next(error_page(error.code, payload.mode))


def error_page(code: ErrorCode, mode: OAuthMode = "login") -> str:
    """Creators who were connecting an account are logged in, so they go back to the welcome page."""
    if mode == "connect":
        return f"{WELCOME_PAGE}?{urlencode({'error': code.value})}"
    return f"{LOGIN_PAGE}?{urlencode({'error': code.value} | ({'mode': mode} if mode == 'signup' else {}))}"


async def _complete(
    ctx: AuthContext, platform: Platform, payload: OAuthStatePayload, code: str, caller: Caller
) -> Next:
    provider = await _open_provider(ctx, platform, payload.mode)
    async with _platform_calls(platform):
        tokens = await provider.exchange_code(code, verifier=pkce_verifier(payload.state, ctx.secret_key))
        if tokens.scopes is not None and not set(provider.required_scopes) <= set(tokens.scopes):
            raise AppError(ErrorCode.MISSING_PERMISSIONS, "Please allow all the read-only permissions.")
        shared = await provider.list_accounts(tokens.access_token)
    attempt = Attempt(
        platform=platform,
        mode=payload.mode,
        handle=payload.handle,
        lanes=payload.lanes or [],
        terms_version=payload.terms_version,
        consent=payload.consent,
        session_hash=payload.session_hash,
        tokens=_Tokens.pack(tokens),
        accounts=[SharedAccount(id=account.id, username=account.username) for account in shared],
    )
    account = await _pick(ctx, attempt, shared)
    if account is None:
        return Next(f"{LOGIN_PAGE}?step=account", pending=await _wait(ctx, attempt))
    return await _finish(ctx, attempt, account, caller)


async def _pick(ctx: AuthContext, attempt: Attempt, shared: list[Account]) -> Account | None:
    """The account to use, or None if the creator has to say."""
    if len(shared) == 1:
        return shared[0]
    if attempt.mode == "login":
        async with ctx.db() as db:
            known = await accounts.find_accounts(db, attempt.platform, [account.id for account in shared])
        usable = [account for account in known if account.status != "revoked"]
        if not usable:
            _refuse_deleted(known)
            raise _no_account()
        if len({account.creator_id for account in usable}) == 1:
            return next(account for account in shared if account.id == usable[0].platform_user_id)
    return None


async def _finish(ctx: AuthContext, attempt: Attempt, account: Account, caller: Caller) -> Next:
    async with ctx.db() as db:
        found = await accounts.find_accounts(db, attempt.platform, [account.id])
    if attempt.mode == "connect":
        return await _connect(ctx, attempt, account, found, caller)
    _refuse_deleted(found)
    if found and found[0].status != "revoked":
        return await _log_in(ctx, attempt, found[0], caller)
    if attempt.mode == "login":
        raise _no_account()
    if found:  # disconnected by its owner, not yet deleted
        raise _linked_elsewhere()
    return await _sign_up(ctx, attempt, account, caller)


async def _log_in(ctx: AuthContext, attempt: Attempt, known: KnownAccount, caller: Caller) -> Next:
    if known.creator_status != "active":
        raise AppError(ErrorCode.ACCOUNT_INACTIVE, "This account isn't active. Please contact us.")
    provider = ctx.providers.get(attempt.platform)
    if provider is not None and provider.issues_refresh_tokens and attempt.tokens.refresh_token is None:
        if attempt.consent:
            raise _connect_failed()  # Google showed its permissions page and still sent none
        if known.status != "active" or not known.has_refresh_token:
            raise ConsentNeededError
    if known.two_factor:  # nothing is saved and nobody is logged in until the code is right
        waiting = attempt.model_copy(
            update={"step": "code", "platform_user_id": known.platform_user_id, "creator_id": known.creator_id}
        )
        return Next(f"{LOGIN_PAGE}?step=code", pending=await _wait(ctx, waiting))
    return await _enter(ctx, attempt, known, caller)


async def _enter(ctx: AuthContext, attempt: Attempt, known: KnownAccount, caller: Caller) -> Next:
    async with ctx.db() as db:
        if not await accounts.save_tokens(db, known, attempt.tokens.unpack(), ctx.cipher, reactivate=False):
            raise _no_account()
    session = await _new_session(ctx, known.creator_id, caller)
    if not known.two_factor:
        # 2FA may have been turned on at this very moment. That first saves it, then ends all sessions, so either it
        # ended this new one, or we see it here.
        async with ctx.db() as db:
            if await db.get(CreatorTwoFactor, known.creator_id) is not None:
                await ctx.sessions.delete(session)
                raise AppError(ErrorCode.SESSION_EXPIRED, "Please log in again.", HTTPStatus.UNAUTHORIZED)
    page = f"{WELCOME_PAGE}?notice=already_member" if attempt.mode == "signup" else WELCOME_PAGE
    return Next(page, session=session)


async def _sign_up(ctx: AuthContext, attempt: Attempt, account: Account, caller: Caller) -> Next:
    if not attempt.handle or not attempt.terms_version:
        raise _connect_failed()
    profile = await _eligible_profile(ctx, attempt, account)
    try:
        async with ctx.db() as db:
            creator_id = await accounts.create_creator(
                db,
                handle=attempt.handle,
                lanes=attempt.lanes,
                terms_version=attempt.terms_version,
                platform=attempt.platform,
                profile=profile,
                tokens=attempt.tokens.unpack(),
                cipher=ctx.cipher,
            )
    except HandleTakenError:
        raise _handle_taken() from None
    except AccountTakenError:  # the same person in two tabs, most likely
        raise _linked_elsewhere() from None
    log.info("creator_signed_up", platform=attempt.platform.value)
    return Next(f"{WELCOME_PAGE}?new=1", session=await _new_session(ctx, creator_id, caller))


async def _connect(
    ctx: AuthContext,
    attempt: Attempt,
    account: Account,
    found: list[KnownAccount],
    caller: Caller,
) -> Next:
    """The session stays, and no 2FA code is asked for: it is a recent session, made after any code was entered."""
    session = caller.session
    if session is None or session.hash != attempt.session_hash:
        raise AppError(ErrorCode.LOGIN_AGAIN, "Please log in again before connecting an account.")
    creator_id = uuid.UUID(session.data.creator_id)
    async with ctx.db() as db:
        creator = await db.get(Creator, creator_id)
    if creator is None or creator.status != "active":
        raise AppError(ErrorCode.ACCOUNT_INACTIVE, "This account isn't active. Please contact us.")
    if found:
        if found[0].creator_id != creator_id:
            raise _linked_elsewhere()
        async with ctx.db() as db:
            if not await accounts.save_tokens(db, found[0], attempt.tokens.unpack(), ctx.cipher, reactivate=True):
                raise _linked_elsewhere()
    else:
        profile = await _eligible_profile(ctx, attempt, account)
        try:
            async with ctx.db() as db:
                await accounts.add_account(
                    db,
                    creator_id,
                    platform=attempt.platform,
                    profile=profile,
                    tokens=attempt.tokens.unpack(),
                    cipher=ctx.cipher,
                )
        except AccountTakenError:
            raise _linked_elsewhere() from None
    return Next(f"{WELCOME_PAGE}?connected={attempt.platform.value}")


async def _eligible_profile(ctx: AuthContext, attempt: Attempt, account: Account) -> Profile:
    provider = ctx.providers.get(attempt.platform)
    if provider is None:
        raise _connect_failed()
    if provider.issues_refresh_tokens and attempt.tokens.refresh_token is None:
        raise _connect_failed()  # the account would stop working within the hour
    profile = account.profile
    if profile is None:
        async with _platform_calls(attempt.platform):
            profile = await provider.fetch_profile(attempt.tokens.access_token, account.id)
    # A refused creator's token is simply forgotten. Revoking it would end all our access to that Google account,
    # including another channel that is already connected.
    rules.check_eligible(attempt.platform, profile, ctx.settings)
    return profile


# --- One more step ----------------------------------------------------------------------------------------------


async def _wait(ctx: AuthContext, attempt: Attempt) -> str:
    token = secrets.token_urlsafe(32)
    await ctx.pending.put(hash_session_token(token), attempt.model_dump_json())
    return token


async def waiting(ctx: AuthContext, token: str | None) -> Attempt:
    """The sign-in this browser has to finish."""
    raw = await ctx.pending.get(hash_session_token(token)) if token else None
    if raw is not None:
        try:
            return Attempt.model_validate_json(raw)
        except ValidationError:  # written by another release
            pass
    raise AppError(ErrorCode.SESSION_EXPIRED, "Your sign-in expired. Please start again.", HTTPStatus.UNAUTHORIZED)


async def choose_account(ctx: AuthContext, token: str | None, account_id: str, caller: Caller) -> Next:
    attempt = await waiting(ctx, token)
    chosen = next((account for account in attempt.accounts if account.id == account_id), None)
    if attempt.step != "account" or chosen is None:
        raise AppError(ErrorCode.NOT_FOUND, "That account isn't one of the choices.", HTTPStatus.NOT_FOUND)
    await _open_provider(ctx, attempt.platform, attempt.mode)  # it may have been paused meanwhile
    # Kept until it works, so that someone who picked a small account can pick another one.
    result = await _finish(ctx, attempt, Account(chosen.id, chosen.username), caller)
    await forget(ctx, token)
    return result


async def enter_code(ctx: AuthContext, token: str | None, code: str, caller: Caller) -> Next:
    attempt = await waiting(ctx, token)
    if attempt.step != "code" or attempt.creator_id is None or attempt.platform_user_id is None:
        raise AppError(ErrorCode.SESSION_EXPIRED, "Your sign-in expired. Please start again.", HTTPStatus.UNAUTHORIZED)
    await _open_provider(ctx, attempt.platform, attempt.mode)  # it may have been paused meanwhile
    await two_factor.use_code(ctx, attempt.creator_id, code)
    async with ctx.db() as db:  # things may have changed in the last five minutes
        found = await accounts.find_accounts(db, attempt.platform, [attempt.platform_user_id])
    if not found or found[0].creator_id != attempt.creator_id:
        raise _no_account()
    if found[0].creator_status != "active":
        raise AppError(ErrorCode.ACCOUNT_INACTIVE, "This account isn't active. Please contact us.")
    result = await _enter(ctx, attempt, found[0], caller)
    await forget(ctx, token)
    return result


async def forget(ctx: AuthContext, token: str | None) -> None:
    if token:
        await ctx.pending.delete(hash_session_token(token))


async def _new_session(ctx: AuthContext, creator_id: uuid.UUID, caller: Caller) -> str:
    """Always a new token, so one planted or seen before the log-in is worthless after it."""
    token, _ = await ctx.sessions.create(creator_id, user_agent=caller.user_agent, ip=caller.ip)
    if caller.session is not None:
        await ctx.sessions.delete(caller.session.token)
    return token


# --- Errors -----------------------------------------------------------------------------------------------------


@asynccontextmanager
async def _platform_calls(platform: Platform) -> AsyncIterator[None]:
    try:
        async with asyncio.timeout(PLATFORM_BUDGET_SECONDS):
            yield
    except TimeoutError:
        log.warning("platform_budget_used_up", platform=platform.value)
        raise _unavailable() from None
    except ProviderError as error:
        if error.kind is ErrorKind.NO_ACCOUNT:
            if platform is Platform.YOUTUBE:
                raise AppError(ErrorCode.NO_YOUTUBE_CHANNEL, "That Google account has no YouTube channel.") from None
            raise AppError(
                ErrorCode.NO_INSTAGRAM_ACCOUNT, "No Professional Instagram account was shared with us."
            ) from None
        # MISCONFIGURED is our mistake, already logged as an error: trying again at once won't help the creator.
        raise (
            _unavailable() if error.transient or error.kind is ErrorKind.MISCONFIGURED else _connect_failed()
        ) from None


def _unavailable() -> AppError:
    return AppError(ErrorCode.PLATFORM_UNAVAILABLE, "This platform isn't responding. Please try again later.", 503)


def _connect_failed() -> AppError:
    return AppError(ErrorCode.CONNECT_FAILED, "We couldn't finish connecting. Please try again.")


def _refuse_deleted(known: list[KnownAccount]) -> None:
    if any(account.creator_status == "deleted" for account in known):
        raise AppError(
            ErrorCode.ACCOUNT_DELETED, "This account is being deleted. Write to us in the next days to keep it."
        )


def _no_account() -> AppError:
    return AppError(ErrorCode.NO_ACCOUNT, "No peach club. account uses that profile yet.", HTTPStatus.NOT_FOUND)


def _linked_elsewhere() -> AppError:
    return AppError(ErrorCode.ACCOUNT_LINKED_ELSEWHERE, "That account is already linked.", HTTPStatus.CONFLICT)


def _handle_taken() -> AppError:
    return AppError(ErrorCode.HANDLE_TAKEN, "That handle is already taken.", HTTPStatus.CONFLICT)
