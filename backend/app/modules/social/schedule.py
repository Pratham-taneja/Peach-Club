"""The durable sync schedule in Postgres: claim, guarded writes and the quota ledger (docs/M6-DESIGN.md section 2).

Many workers can run at once. A claim gives one of them an account for ``LEASE``; every write it makes goes through
:func:`write`, which does nothing once the account was disconnected, connected again or claimed by another worker.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy import ColumnElement, Date, Interval, cast, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.social.models import ProviderQuotaUsage, SocialAccount
from app.modules.social.providers.base import Platform

Sessions = async_sessionmaker[AsyncSession]

LEASE = timedelta(minutes=15)  # must be longer than sync.TIMEOUT_SECONDS
ROUTINE, REQUESTED, FIRST = 0, 1, 2  # social_accounts.sync_priority
APP_BUCKET = "app"
_GOOGLE_ZONE = "America/Los_Angeles"  # Google's quota day starts at midnight there


@dataclass(frozen=True, slots=True)
class Claim:
    """An account to sync, and the attempt id that proves it is still ours."""

    id: uuid.UUID
    attempt: uuid.UUID
    platform: Platform
    platform_user_id: str
    first: bool  # the first sync after connecting
    failures: int
    problem: str | None
    token_expires_at: datetime | None
    access_token_enc: str | None = field(repr=False)
    refresh_token_enc: str | None = field(repr=False)


def after(delay: timedelta) -> ColumnElement[datetime]:
    """``now() + delay`` by the database's clock, so the app servers' clocks don't matter."""
    return func.now() + cast(delay, Interval)


async def claim(db: Sessions, platform: Platform, *, limit: int, first: bool) -> list[Claim]:
    """Take up to ``limit`` due accounts: only first syncs, or only the others (requested ones before routine)."""
    accounts: list[SocialAccount] = []
    async with db() as session:
        for priority in (
            (FIRST,) if first else (REQUESTED, ROUTINE)
        ):  # one by one, so the index gives exactly the due ones
            if len(accounts) < limit:
                accounts += await _take(session, platform, priority, limit - len(accounts))
        await session.commit()
    return [
        Claim(
            id=account.id,
            attempt=attempt,
            platform=platform,
            platform_user_id=account.platform_user_id,
            first=first,
            failures=account.sync_failures,
            problem=account.sync_problem,
            token_expires_at=account.token_expires_at,
            access_token_enc=account.access_token_enc,
            refresh_token_enc=account.refresh_token_enc,
        )
        for account in accounts
        if (attempt := account.sync_attempt_id) is not None
    ]


async def _take(session: AsyncSession, platform: Platform, priority: int, limit: int) -> Sequence[SocialAccount]:
    due = (
        select(SocialAccount.id)
        .where(
            SocialAccount.status == "active",
            SocialAccount.platform == platform.value,
            SocialAccount.sync_priority == priority,
            SocialAccount.next_sync_at <= func.now(),
            or_(SocialAccount.sync_lease_until.is_(None), SocialAccount.sync_lease_until < func.now()),
        )
        .order_by(SocialAccount.next_sync_at)
        .limit(limit)
        .with_for_update(skip_locked=True)
        # Without this, Postgres may run the subquery several times, and each time lock other accounts.
        .cte("due")
        .prefix_with("MATERIALIZED", dialect="postgresql")
    )
    taken = (
        update(SocialAccount)
        .where(SocialAccount.id.in_(select(due.c.id)))
        .values(sync_lease_until=after(LEASE), sync_attempt_id=func.gen_random_uuid())
        .returning(SocialAccount)
        .execution_options(synchronize_session=False)
    )
    return (await session.scalars(taken)).all()


async def write_in(session: AsyncSession, claimed: Claim, **values: Any) -> bool:
    """Change the claimed account inside the caller's transaction. False if it is no longer ours: roll back."""
    changed = await session.scalar(
        update(SocialAccount)
        .where(
            SocialAccount.id == claimed.id,
            SocialAccount.sync_attempt_id == claimed.attempt,
            SocialAccount.status == "active",
        )
        .values(values)
        .returning(SocialAccount.id)
        .execution_options(synchronize_session=False)
    )
    return changed is not None


async def write(db: Sessions, claimed: Claim, **values: Any) -> bool:
    async with db() as session:
        changed = await write_in(session, claimed, **values)
        await session.commit()
    return changed


FINISHED: dict[str, Any] = {"sync_lease_until": None, "sync_attempt_id": None}
"""Ends the claim. Part of the last write of every sync."""


# --- Quota --------------------------------------------------------------------------------------------------------


def _google_day() -> ColumnElement[Any]:
    return cast(func.timezone(_GOOGLE_ZONE, func.now()), Date)


def next_google_day() -> ColumnElement[Any]:
    return func.timezone(_GOOGLE_ZONE, func.date_trunc("day", func.timezone(_GOOGLE_ZONE, func.now())) + timedelta(1))


async def reserve(db: Sessions, platform: Platform, units: int, *, limit: int) -> bool:
    """Take ``units`` from today's budget *before* calling the platform, or nothing if that would pass ``limit``."""
    if units > limit:
        return False
    row = insert(ProviderQuotaUsage).values(
        provider=platform.value, bucket=APP_BUCKET, quota_day=_google_day(), units_used=units
    )
    taken = row.on_conflict_do_update(
        index_elements=["provider", "bucket", "quota_day"],
        set_={"units_used": ProviderQuotaUsage.units_used + units, "updated_at": func.now()},
        where=ProviderQuotaUsage.units_used + units <= limit,
    ).returning(ProviderQuotaUsage.units_used)
    async with db() as session:
        used = await session.scalar(taken)
        await session.commit()
    return used is not None
