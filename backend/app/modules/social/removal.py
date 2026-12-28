"""Erasing what we collected (docs/M6-DESIGN.md section 5). Database only: no platform calls, sessions or requests.

Losing access and erasing are two steps. First the tokens go and the account gets a ``delete_after``; the hourly
:func:`purge` erases the rest once that has passed. Whoever changes a creator's accounts locks the creator first
(:func:`lock_creator`), and every purge statement checks the status and the date again under that lock, so a creator
who came back in time loses nothing.
"""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from datetime import timedelta
from typing import Any

import structlog
from sqlalchemy import ColumnElement, delete, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from app.modules.creators.models import Creator
from app.modules.social import schedule
from app.modules.social.models import (
    AccountPost,
    AudienceDemographic,
    DeletionRequest,
    MetricSnapshot,
    MonthlyViews,
    SocialAccount,
)
from app.modules.social.providers.base import Platform
from app.modules.social.schedule import Sessions
from app.modules.social.tokens import ERASED

log = structlog.get_logger(__name__)

GRACE = timedelta(days=6)  # between losing access and erasing. We, and YouTube's rules, promise 7 days.
KEEP_NUMBERS = timedelta(days=730)
KEEP_YOUTUBE_WITHOUT_TERMS = timedelta(days=30)
KEEP_AUDIENCE = timedelta(days=30)  # only the newest is ever shown
KEEP_YOUTUBE_PROFILE = timedelta(days=30)  # unless refreshed; YouTube's rule
KEEP_POSTS = timedelta(days=30)  # unless refreshed; the same rule, and old Instagram pictures no longer load

ACCOUNTS_AT_A_TIME = 20
RETENTION_ACCOUNTS_AT_A_TIME = 200

# What changes at once, ready for an UPDATE of social_accounts.
DISCONNECTED: dict[str, Any] = {"status": "revoked", "delete_after": schedule.after(GRACE)}
DISCONNECTED |= ERASED | schedule.FINISHED
WITHDRAWN: dict[str, Any] = DISCONNECTED | {"status": "needs_reconnect", "sync_problem": None}

_PROFILE: dict[str, Any] = {"username": None, "display_name": None, "avatar_url": None}
BLANK: dict[str, Any] = _PROFILE | {"last_synced_at": None}
_RETENTION_LOCK = 0x50430006  # any number no other advisory lock uses


async def lock_creator(db: AsyncSession, creator_id: uuid.UUID) -> str | None:
    """Wait for anyone else changing this creator's accounts. Returns the creator's status, None if erased."""
    return await db.scalar(select(Creator.status).where(Creator.id == creator_id).with_for_update(key_share=True))


async def erase_stats(db: AsyncSession, account_id: uuid.UUID) -> None:
    for table in (MetricSnapshot, AudienceDemographic, AccountPost, MonthlyViews):
        await db.execute(delete(table).where(table.social_account_id == account_id))


async def complete_requests(db: AsyncSession, account_id: uuid.UUID, *, kind: str | None = None) -> int:
    """Mark Meta's requests about this account as done. Returns how many there were."""
    query = update(DeletionRequest).where(
        DeletionRequest.social_account_id == account_id, DeletionRequest.completed_at.is_(None)
    )
    if kind is not None:
        query = query.where(DeletionRequest.kind == kind)
    done = await db.scalars(query.values(completed_at=func.now(), person_id=None).returning(DeletionRequest.code))
    return len(done.all())


async def honour_deletion_requests(db: AsyncSession, account_id: uuid.UUID) -> bool:
    """The creator connects the account again. If they had asked Meta to delete the data, the old data goes all the
    same, and this returns True."""
    asked = await complete_requests(db, account_id, kind="deletion") > 0
    await complete_requests(db, account_id)  # "deauthorize": no longer true
    if asked:
        await erase_stats(db, account_id)
        await db.execute(update(SocialAccount).where(SocialAccount.id == account_id).values(BLANK))
    return asked


# --- The hourly purge ---------------------------------------------------------------------------------------------


async def purge(db: Sessions, *, youtube_terms: bool) -> None:
    """Safe to run at any time, by several workers at once, and to break off anywhere."""
    erased = await _each_due(db, "revoked", _erase_account)
    blanked = await _each_due(db, "needs_reconnect", _blank_account)
    creators = await _erase_creators(db)
    await _erase_old_rows(db, youtube_terms=youtube_terms)
    if erased or blanked or creators:
        log.info("purge_finished", accounts_erased=erased, accounts_blanked=blanked, creators_erased=creators)


async def _pages(
    db: Sessions, column: InstrumentedAttribute[uuid.UUID], size: int, *where: ColumnElement[bool]
) -> AsyncIterator[list[uuid.UUID]]:
    """Ids in order, a page at a time, each once: a row that can't be erased doesn't stop the others."""
    last: uuid.UUID | None = None
    while True:
        query = select(column).where(*where).order_by(column).limit(size)
        async with db() as session:
            ids = list(await session.scalars(query if last is None else query.where(column > last)))
        if not ids:
            return
        yield ids
        last = ids[-1]


async def _each_due(db: Sessions, status: str, erase: Callable[[AsyncSession, SocialAccount], Awaitable[None]]) -> int:
    due = (SocialAccount.status == status, SocialAccount.delete_after <= func.now())
    count = 0
    async for ids in _pages(db, SocialAccount.id, ACCOUNTS_AT_A_TIME, *due):
        for account_id in ids:
            async with db() as session:
                creator_id = await session.scalar(
                    select(SocialAccount.creator_id).where(SocialAccount.id == account_id)
                )
                if creator_id is None:
                    continue
                await lock_creator(session, creator_id)
                account = await session.scalar(
                    select(SocialAccount).where(SocialAccount.id == account_id, *due).with_for_update()
                )
                if account is None:  # connected again just now
                    continue
                await erase(session, account)
                await complete_requests(session, account_id)
                await session.commit()
                count += 1
    return count


async def _erase_account(db: AsyncSession, account: SocialAccount) -> None:
    await db.execute(delete(SocialAccount).where(SocialAccount.id == account.id))  # its stats go with it
    left = select(SocialAccount.id).where(SocialAccount.creator_id == account.creator_id).exists()
    # Without an account nobody can log in any more, so nothing of the creator may stay.
    await db.execute(delete(Creator).where(Creator.id == account.creator_id, ~left))


async def _blank_account(db: AsyncSession, account: SocialAccount) -> None:
    """The platform's id stays: it is how the creator logs in and connects again."""
    await erase_stats(db, account.id)
    blank = update(SocialAccount).where(SocialAccount.id == account.id)
    await db.execute(blank.values(BLANK | {"scopes": [], "delete_after": None}))


async def _erase_creators(db: Sessions) -> int:
    due = (Creator.status == "deleted", Creator.delete_after <= func.now())
    count = 0
    async for ids in _pages(db, Creator.id, ACCOUNTS_AT_A_TIME, *due):
        for creator_id in ids:
            async with db() as session:
                await lock_creator(session, creator_id)
                accounts = await session.scalars(select(SocialAccount.id).where(SocialAccount.creator_id == creator_id))
                for account_id in accounts.all():
                    await complete_requests(session, account_id)
                gone = await session.scalar(delete(Creator).where(Creator.id == creator_id, *due).returning(Creator.id))
                if gone is not None:  # otherwise we undid the deletion just now: roll back
                    await session.commit()
                    count += 1
    return count


async def _erase_old_rows(db: Sessions, *, youtube_terms: bool) -> None:
    for platform in Platform:
        limited = platform is Platform.YOUTUBE and not youtube_terms
        keep = KEEP_YOUTUBE_WITHOUT_TERMS if limited else KEEP_NUMBERS
        async for ids in _pages(
            db, SocialAccount.id, RETENTION_ACCOUNTS_AT_A_TIME, SocialAccount.platform == platform.value
        ):
            async with db() as session:
                await session.execute(select(func.pg_advisory_xact_lock(_RETENTION_LOCK)))  # one worker at a time
                if platform is Platform.YOUTUBE:
                    await _erase_stale_profiles(session, ids)
                # per account, so the existing indexes find the rows
                for table, age in (
                    (MetricSnapshot, keep),
                    (AudienceDemographic, KEEP_AUDIENCE),
                    (AccountPost, KEEP_POSTS),
                    (MonthlyViews, keep),
                ):
                    await session.execute(
                        delete(table).where(table.social_account_id.in_(ids), table.captured_at < schedule.after(-age))
                    )
                await session.commit()


async def _erase_stale_profiles(db: AsyncSession, ids: list[uuid.UUID]) -> None:
    refreshed = func.coalesce(SocialAccount.last_synced_at, SocialAccount.connected_at)
    await db.execute(
        update(SocialAccount)
        .where(
            SocialAccount.id.in_(ids),
            or_(*(getattr(SocialAccount, name).is_not(None) for name in _PROFILE)),
            refreshed < schedule.after(-KEEP_YOUTUBE_PROFILE),
        )
        .values(_PROFILE)
    )
