"""Optional two-factor authentication with an authenticator app (docs/M5-DESIGN.md section 4)."""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from http import HTTPStatus
from urllib.parse import quote, urlencode

import structlog
from sqlalchemy import any_, delete, func, update
from sqlalchemy.dialects.postgresql import insert

from app.core.errors import AppError, ErrorCode
from app.core.totp import DIGITS, hash_recovery_code, matching_step, new_recovery_codes, new_secret
from app.modules.auth.context import AuthContext, Caller, CurrentSession
from app.modules.auth.models import CreatorTwoFactor

log = structlog.get_logger(__name__)

ISSUER = "peach club."
# Six digits can be guessed, so tries are few: at most 20 a day, a chance of about 1 in 17,000.
CODE_LIMITS = (("2fa_code", 5, 15 * 60), ("2fa_code_day", 20, 24 * 3600))
# Counted separately, so a creator whose tries were used up (by anyone) still gets in with a recovery code.
RECOVERY_LIMITS = (("2fa_recovery", 10, 15 * 60),)


@dataclass(frozen=True, slots=True)
class Setup:
    secret: str = field(repr=False)
    uri: str = field(repr=False)


@dataclass(frozen=True, slots=True)
class TurnedOn:
    recovery_codes: list[str] = field(repr=False)
    session: str = field(repr=False)


async def begin_setup(ctx: AuthContext, creator_id: uuid.UUID, handle: str, session: CurrentSession) -> Setup:
    if not session.data.is_recent:  # or someone with a stolen session could lock the creator out
        raise AppError(ErrorCode.LOGIN_AGAIN, "Please log in again first.", HTTPStatus.FORBIDDEN)
    async with ctx.db() as db:
        if await db.get(CreatorTwoFactor, creator_id) is not None:
            raise _already_on()
    secret = new_secret()
    await ctx.setups.put(session.hash, secret)
    label = quote(f"{ISSUER}:{handle}")
    return Setup(secret, f"otpauth://totp/{label}?{urlencode({'secret': secret, 'issuer': ISSUER}, quote_via=quote)}")


async def confirm_setup(
    ctx: AuthContext, creator_id: uuid.UUID, session: CurrentSession, code: str, caller: Caller
) -> TurnedOn:
    secret = await ctx.setups.get(session.hash)
    if secret is None:
        raise AppError(ErrorCode.SESSION_EXPIRED, "That took too long. Please start the setup again.")
    await _limit(ctx, creator_id, CODE_LIMITS)
    step = matching_step(secret, _clean(code), now=time.time())
    if step is None:
        raise _wrong_code()
    codes = new_recovery_codes()
    async with ctx.db() as db:
        created = await db.scalar(
            insert(CreatorTwoFactor)
            .values(
                creator_id=creator_id,
                secret_enc=ctx.cipher.encrypt(secret),
                last_used_step=step,
                recovery_code_hashes=_hashes(creator_id, codes),
            )
            .on_conflict_do_nothing()
            .returning(CreatorTwoFactor.creator_id)
        )
        await db.commit()
    if created is None:
        raise _already_on()
    await ctx.setups.delete(session.hash)
    # Every other device logged in without a code, so it has to log in again.
    await ctx.sessions.delete_all_for_creator(creator_id)
    token, _ = await ctx.sessions.create(creator_id, user_agent=caller.user_agent, ip=caller.ip)
    log.info("two_factor_on")
    return TurnedOn(codes, token)


async def use_code(ctx: AuthContext, creator_id: uuid.UUID, raw: str) -> None:
    """Accept a six-digit or a recovery code, once. Raises ``invalid_code`` or ``rate_limited``."""
    code = _clean(raw)
    if len(code) == DIGITS:
        await _limit(ctx, creator_id, CODE_LIMITS)
        async with ctx.db() as db:
            row = await db.get(CreatorTwoFactor, creator_id)
            if row is None:
                raise _off()
            step = matching_step(ctx.cipher.decrypt(row.secret_enc), code, now=time.time())
            if step is None:
                raise _wrong_code()
            # Conditional, so of two requests with the same code only one wins.
            used = await db.scalar(
                update(CreatorTwoFactor)
                .where(CreatorTwoFactor.creator_id == creator_id, CreatorTwoFactor.last_used_step < step)
                .values(last_used_step=step)
                .returning(CreatorTwoFactor.creator_id)
            )
            await db.commit()
    else:
        await _limit(ctx, creator_id, RECOVERY_LIMITS)
        hashed = hash_recovery_code(str(creator_id), code)
        async with ctx.db() as db:
            used = await db.scalar(
                update(CreatorTwoFactor)
                .where(
                    CreatorTwoFactor.creator_id == creator_id,
                    any_(CreatorTwoFactor.recovery_code_hashes) == hashed,
                )
                .values(recovery_code_hashes=func.array_remove(CreatorTwoFactor.recovery_code_hashes, hashed))
                .returning(CreatorTwoFactor.creator_id)
            )
            await db.commit()
        if used is not None:
            log.info("two_factor_recovery_code_used")
    if used is None:
        raise _wrong_code()


async def require_code(ctx: AuthContext, creator_id: uuid.UUID, code: str | None) -> None:
    """For sensitive changes: nothing to do while 2FA is off."""
    async with ctx.db() as db:
        if await db.get(CreatorTwoFactor, creator_id) is None:
            return
    if not code:
        raise AppError(ErrorCode.INVALID_CODE, "Please enter a code from your authenticator app.")
    await use_code(ctx, creator_id, code)


async def turn_off(ctx: AuthContext, creator_id: uuid.UUID, code: str) -> None:
    await use_code(ctx, creator_id, code)
    async with ctx.db() as db:
        await db.execute(delete(CreatorTwoFactor).where(CreatorTwoFactor.creator_id == creator_id))
        await db.commit()
    log.info("two_factor_off")


async def replace_recovery_codes(ctx: AuthContext, creator_id: uuid.UUID, code: str) -> list[str]:
    await use_code(ctx, creator_id, code)
    codes = new_recovery_codes()
    async with ctx.db() as db:
        await db.execute(
            update(CreatorTwoFactor)
            .where(CreatorTwoFactor.creator_id == creator_id)
            .values(recovery_code_hashes=_hashes(creator_id, codes))
        )
        await db.commit()
    return codes


def _clean(code: str) -> str:
    return "".join(code.split())


def _hashes(creator_id: uuid.UUID, codes: list[str]) -> list[str]:
    return [hash_recovery_code(str(creator_id), code) for code in codes]


async def _limit(ctx: AuthContext, creator_id: uuid.UUID, limits: tuple[tuple[str, int, int], ...]) -> None:
    for scope, limit, window in limits:
        result = await ctx.limiter.hit(scope, str(creator_id), limit=limit, window_seconds=window)
        if not result.allowed:
            raise AppError(
                ErrorCode.RATE_LIMITED,
                "Too many tries. Please wait, or use a recovery code.",
                HTTPStatus.TOO_MANY_REQUESTS,
                headers={"Retry-After": str(result.retry_after)},
            )


def _wrong_code() -> AppError:
    return AppError(ErrorCode.INVALID_CODE, "That code isn't right, or was already used.")


def _already_on() -> AppError:
    return AppError(ErrorCode.TWO_FACTOR_ON, "Two-factor authentication is already on.", HTTPStatus.CONFLICT)


def _off() -> AppError:
    return AppError(ErrorCode.TWO_FACTOR_OFF, "Two-factor authentication is off.", HTTPStatus.CONFLICT)
