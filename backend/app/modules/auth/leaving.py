"""Disconnecting an account and deleting the creator account (docs/M6-DESIGN.md section 5).

Our own copy goes first and in one transaction. Only then the platform is told, with no database connection held, so
a platform that doesn't answer can't keep us from erasing.
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from http import HTTPStatus

import structlog
from redis.exceptions import RedisError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, ErrorCode
from app.modules.auth import accounts, two_factor
from app.modules.auth.context import AuthContext, CurrentSession
from app.modules.creators.models import Creator
from app.modules.social import removal
from app.modules.social.models import SocialAccount
from app.modules.social.providers.base import Platform, TokenSet

log = structlog.get_logger(__name__)

REVOKE_SECONDS = 5.0


@dataclass(frozen=True, slots=True)
class _Access:
    """What we need to tell the platform, read before our copy is erased."""

    platform: Platform
    access_token_enc: str = field(repr=False)
    refresh_token_enc: str | None = field(repr=False)


async def disconnect(
    ctx: AuthContext, creator_id: uuid.UUID, account_id: uuid.UUID, session: CurrentSession, code: str | None
) -> list[Platform]:
    """Returns the platforms where our access may still be listed."""
    _require_recent(session)
    async with ctx.db() as db:  # first, so a recovery code isn't used up for nothing
        _pick(await _connected(db, creator_id), account_id)
    await two_factor.require_code(ctx, creator_id, code)
    async with ctx.db() as db:
        await accounts.lock_active_creator(db, creator_id)
        account = _pick(await _connected(db, creator_id), account_id)
        access = _access([account])
        await db.execute(update(SocialAccount).where(SocialAccount.id == account_id).values(removal.DISCONNECTED))
        await db.commit()
    log.info("account_disconnected", account_id=str(account_id))
    return await _tell_platforms(ctx, access)


async def delete_creator(
    ctx: AuthContext, creator: Creator, typed_handle: str, session: CurrentSession, code: str | None
) -> list[Platform]:
    """Returns the platforms where our access may still be listed. Can be undone by us until the purge (README)."""
    _require_recent(session)
    if typed_handle.strip().removeprefix("@").casefold() != creator.handle.casefold():
        raise AppError(ErrorCode.INVALID_HANDLE, "Please type your handle exactly as shown.")
    await two_factor.require_code(ctx, creator.id, code)
    async with ctx.db() as db:
        await accounts.lock_active_creator(db, creator.id)
        access = _access(await _connected(db, creator.id))
        await db.execute(
            update(Creator)
            .where(Creator.id == creator.id)
            .values(status="deleted", delete_after=removal.DISCONNECTED["delete_after"])
        )
        await db.execute(
            update(SocialAccount)
            .where(SocialAccount.creator_id == creator.id, SocialAccount.status != "revoked")
            .values(removal.DISCONNECTED)
        )
        await db.commit()
    log.info("creator_deleted", creator_id=str(creator.id))
    try:
        await ctx.sessions.delete_all_for_creator(creator.id)
    except (RedisError, AppError) as error:  # harmless: every request checks the creator's status too
        log.error("sessions_not_ended", creator_id=str(creator.id), error_type=type(error).__name__)
    return await _tell_platforms(ctx, access)


def _require_recent(session: CurrentSession) -> None:
    if not session.data.is_recent:
        raise AppError(ErrorCode.LOGIN_AGAIN, "Please log in again first.", HTTPStatus.FORBIDDEN)


async def _connected(db: AsyncSession, creator_id: uuid.UUID) -> Sequence[SocialAccount]:
    query = select(SocialAccount).where(SocialAccount.creator_id == creator_id, SocialAccount.status != "revoked")
    return (await db.scalars(query)).all()


def _pick(connected: Sequence[SocialAccount], account_id: uuid.UUID) -> SocialAccount:
    account = next((account for account in connected if account.id == account_id), None)
    if account is None:
        raise AppError(ErrorCode.NOT_FOUND, "Not found.", HTTPStatus.NOT_FOUND)
    if len(connected) == 1:
        raise AppError(
            ErrorCode.LAST_ACCOUNT,
            "This is your only connected account, and how you log in. Connect another one first, or delete your "
            "peach club. account.",
            HTTPStatus.CONFLICT,
        )
    return account


def _access(connected: Sequence[SocialAccount]) -> list[_Access]:
    return [
        _Access(Platform(account.platform), account.access_token_enc, account.refresh_token_enc)
        for account in connected
        if account.access_token_enc is not None  # otherwise access ended before
    ]


async def _tell_platforms(ctx: AuthContext, access: list[_Access]) -> list[Platform]:
    removed = await asyncio.gather(*(_revoke(ctx, item) for item in access))
    return sorted({item.platform for item, done in zip(access, removed, strict=True) if not done})


async def _revoke(ctx: AuthContext, access: _Access) -> bool:
    provider = ctx.providers.get(access.platform)
    if provider is None:
        return False
    try:
        tokens = TokenSet(
            ctx.cipher.decrypt(access.access_token_enc),
            expires_at=None,
            refresh_token=ctx.cipher.decrypt(access.refresh_token_enc) if access.refresh_token_enc else None,
        )
        async with asyncio.timeout(REVOKE_SECONDS):
            return await provider.revoke(tokens)
    except Exception as error:  # our copy is gone already, and that must be the answer
        log.warning("revoke_failed", platform=access.platform.value, error_type=type(error).__name__)
        return False
