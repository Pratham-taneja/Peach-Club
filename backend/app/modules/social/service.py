"""A creator's own stats. Reads only our database, never a platform, so a slow platform can't slow a page.

Every query names the creator: someone else's account and one that doesn't exist look the same.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import UTC, date, datetime, timedelta
from http import HTTPStatus
from typing import Any

from sqlalchemy import ColumnElement, Date, and_, cast, func, or_, select, true, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.modules.social import schedule
from app.modules.social.models import AccountPost, AudienceDemographic, MetricSnapshot, MonthlyViews, SocialAccount
from app.modules.social.projection import project
from app.modules.social.providers.base import Platform
from app.modules.social.schemas import (
    AccountStats,
    AudienceBreakdown,
    History,
    HistoryPoint,
    MonthEstimate,
    MonthPoint,
    Numbers,
    PostSummary,
    SocialAccountSummary,
    SyncState,
    SyncStatus,
    Views,
)

# YouTube's budget is shared by all creators, and its public numbers move slowly.
UPDATE_COOLDOWN = {Platform.INSTAGRAM: timedelta(hours=1), Platform.YOUTUBE: timedelta(hours=6)}
LATE_AFTER = timedelta(hours=36)  # numbers are refreshed about once a day
YOUTUBE_DAYS_WITHOUT_TERMS = 30
INDIA = "Asia/Kolkata"
MONTHS_SHOWN = 24
SETTLED_AFTER = timedelta(days=3)  # a month's last days arrive late on both platforms

_Row = tuple[SocialAccount, MetricSnapshot | None, datetime]


def not_found() -> AppError:
    return AppError(ErrorCode.NOT_FOUND, "Not found.", HTTPStatus.NOT_FOUND)


# --- Reading ------------------------------------------------------------------------------------------------------


async def list_accounts(db: AsyncSession, creator_id: uuid.UUID, settings: Settings) -> list[SocialAccountSummary]:
    return [_summary(row, settings) for row in await _accounts(db, creator_id)]


async def stats(db: AsyncSession, creator_id: uuid.UUID, account_id: uuid.UUID, settings: Settings) -> AccountStats:
    rows = await _accounts(db, creator_id, SocialAccount.id == account_id)
    if not rows:
        raise not_found()
    kind = (AudienceDemographic.audience, AudienceDemographic.dimension)
    newest = await db.scalars(
        select(AudienceDemographic)
        .distinct(*kind)
        .where(AudienceDemographic.social_account_id == account_id)
        .order_by(*kind, AudienceDemographic.captured_at.desc())
    )
    audience = [
        AudienceBreakdown.model_validate(
            {"audience": item.audience, "dimension": item.dimension, "as_of": item.captured_at, "data": item.data}
        )
        for item in newest
    ]
    account, snapshot, now = rows[0]
    posts = await db.scalars(
        select(AccountPost)
        .where(AccountPost.social_account_id == account_id)
        .order_by(AccountPost.published_at.desc(), AccountPost.post_id)
    )
    months = await db.scalars(
        select(MonthlyViews)
        .where(MonthlyViews.social_account_id == account_id)
        .order_by(MonthlyViews.month.desc())
        .limit(MONTHS_SHOWN)
    )
    return AccountStats(
        **dict(_summary(rows[0], settings)),
        audience=audience,
        posts=[PostSummary.model_validate(post, from_attributes=True) for post in posts],
        views=_views(
            [(row.month, row.views) for row in months][::-1],
            snapshot.lifetime_views if snapshot else None,
            now,
            ours=_may_calculate(account.platform, settings),
        ),
    )


def _next_month(month: date) -> date:
    return (month.replace(day=1) + timedelta(days=32)).replace(day=1)


def _views(months: list[tuple[date, int]], lifetime: int | None, now: datetime, *, ours: bool) -> Views:
    settled = (now.astimezone(UTC) - SETTLED_AFTER).date()
    points = [MonthPoint(month=month, views=views, complete=_next_month(month) <= settled) for month, views in months]
    # Only months without a gap up to the newest complete one: an unknown month isn't a month without views.
    run: list[MonthPoint] = []
    for point in (point for point in points if point.complete):
        run = [*run, point] if run and _next_month(run[-1].month) == point.month else [point]
    # A run that ended long ago says nothing about the months to come.
    current = bool(run) and _next_month(_next_month(run[-1].month)) > settled.replace(day=1)
    projection = project([point.views for point in run]) if ours and current else None
    estimates = []
    if projection is not None:
        month = run[-1].month
        for item in projection.months:
            month = _next_month(month)
            estimates.append(MonthEstimate(month=month, views=item.views, low=item.low, high=item.high))
    return Views(
        lifetime=lifetime,
        months=points,
        estimates=estimates,
        estimate_basis=projection.basis if projection else None,
    )


async def history(
    db: AsyncSession, creator_id: uuid.UUID, account_id: uuid.UUID, days: int, settings: Settings
) -> History:
    platform = await db.scalar(
        select(SocialAccount.platform).where(
            SocialAccount.id == account_id, SocialAccount.creator_id == creator_id, SocialAccount.status != "revoked"
        )
    )
    if platform is None:
        raise not_found()
    ours = _may_calculate(platform, settings)
    if not ours:
        days = min(days, YOUTUBE_DAYS_WITHOUT_TERMS)
    day = cast(func.timezone(INDIA, MetricSnapshot.captured_at), Date)
    rows = await db.execute(
        select(day.label("day"), MetricSnapshot.followers, MetricSnapshot.avg_views, MetricSnapshot.er_by_followers)
        .distinct(day)
        .where(
            MetricSnapshot.social_account_id == account_id,
            MetricSnapshot.captured_at > schedule.after(-timedelta(days=days)),
        )
        .order_by(day, MetricSnapshot.captured_at.desc())
    )
    return History(
        points=[
            HistoryPoint(
                day=row.day,
                followers=row.followers,
                avg_views=row.avg_views if ours else None,
                er_by_followers=row.er_by_followers if ours else None,
            )
            for row in rows
        ]
    )


async def _accounts(db: AsyncSession, creator_id: uuid.UUID, *only: ColumnElement[bool]) -> Sequence[_Row]:
    """The creator's connected accounts, each with its newest snapshot, in one statement."""
    newest = aliased(
        MetricSnapshot,
        select(MetricSnapshot)
        .where(MetricSnapshot.social_account_id == SocialAccount.id)
        .order_by(MetricSnapshot.captured_at.desc())
        .limit(1)
        .correlate(SocialAccount)
        .lateral(),
    )
    rows = await db.execute(
        select(SocialAccount, newest, func.now())
        .outerjoin(newest, true())
        .where(SocialAccount.creator_id == creator_id, SocialAccount.status != "revoked", *only)
        .order_by(SocialAccount.created_at)
    )
    return [(account, snapshot, now) for account, snapshot, now in rows]


def _summary(row: _Row, settings: Settings) -> SocialAccountSummary:
    account, snapshot, now = row
    return SocialAccountSummary.model_validate(
        {
            "id": account.id,
            "platform": account.platform,
            "username": account.username,
            "display_name": account.display_name,
            "avatar_url": account.avatar_url,
            "status": account.status,
            "sync": sync_status(account, now),
            "numbers": _numbers(snapshot, ours=_may_calculate(account.platform, settings)) if snapshot else None,
        }
    )


def _may_calculate(platform: str, settings: Settings) -> bool:
    """YouTube allows our own calculations only under its extra terms (docs/M6-DESIGN.md section 6)."""
    return platform != Platform.YOUTUBE.value or settings.yt_reporting_terms_accepted


def _numbers(snapshot: MetricSnapshot, *, ours: bool) -> Numbers:
    if not ours:
        return Numbers(
            as_of=snapshot.captured_at,
            followers=snapshot.followers,
            content_count=snapshot.content_count,
            avg_views=None,
            median_views=None,
            er_by_followers=None,
            er_by_reach=None,
            er_by_views=None,
            sample_size=0,
            by_format={},
        )
    names = Numbers.model_fields.keys() - {"as_of"}
    return Numbers.model_validate({"as_of": snapshot.captured_at} | {name: getattr(snapshot, name) for name in names})


def sync_status(account: SocialAccount, now: datetime) -> SyncStatus:
    state = _state(account, now)
    waiting = state in {"up_to_date", "delayed"}
    return SyncStatus(
        state=state,
        last_synced_at=account.last_synced_at,
        next_sync_at=account.next_sync_at if waiting else None,
        can_update_at=_can_update_at(account) if waiting else None,
    )


def _state(account: SocialAccount, now: datetime) -> SyncState:
    if account.status != "active":
        return "needs_reconnect"
    if account.last_synced_at is None:
        return "delayed" if account.sync_failures or account.sync_problem else "first_sync"
    running = account.sync_lease_until is not None and account.sync_lease_until > now
    if running or (account.sync_priority == schedule.REQUESTED and account.next_sync_at <= now):
        return "syncing"
    return "up_to_date" if now - account.last_synced_at < LATE_AFTER else "delayed"


def _can_update_at(account: SocialAccount) -> datetime:
    last = max(filter(None, (account.last_synced_at, account.sync_requested_at)), default=account.connected_at)
    return last + UPDATE_COOLDOWN[Platform(account.platform)]


# --- "Update now" -------------------------------------------------------------------------------------------------


async def request_sync(db: AsyncSession, creator_id: uuid.UUID, account_id: uuid.UUID) -> SyncStatus:
    """Puts the account ahead of the routine syncs. The limit is part of the statement, so it holds without Redis,
    and of several clicks at once only one counts."""

    def long_ago(column: ColumnElement[Any]) -> ColumnElement[bool]:
        old = [
            and_(SocialAccount.platform == platform.value, column < schedule.after(-cooldown))
            for platform, cooldown in UPDATE_COOLDOWN.items()
        ]
        return or_(column.is_(None), *old)

    mine = (SocialAccount.id == account_id, SocialAccount.creator_id == creator_id)
    account = await db.scalar(
        update(SocialAccount)
        .where(
            *mine,
            SocialAccount.status == "active",
            SocialAccount.sync_priority < schedule.FIRST,
            long_ago(SocialAccount.sync_requested_at.expression),
            long_ago(SocialAccount.last_synced_at.expression),
        )
        .values(sync_requested_at=func.now(), next_sync_at=func.now(), sync_priority=schedule.REQUESTED)
        .returning(SocialAccount)
    )
    await db.commit()
    if account is not None:
        return SyncStatus(state="syncing", last_synced_at=account.last_synced_at, next_sync_at=None, can_update_at=None)

    row = (await db.execute(select(SocialAccount, func.now()).where(*mine))).one_or_none()
    if row is None or row[0].status == "revoked":
        raise not_found()
    account, now = row
    status = sync_status(account, now)
    if status.state == "needs_reconnect":
        raise AppError(ErrorCode.NEEDS_RECONNECT, "Please connect this account again first.", HTTPStatus.CONFLICT)
    if status.can_update_at is not None and account.sync_priority < schedule.FIRST:
        seconds = max(1, int((status.can_update_at - now).total_seconds()))
        raise AppError(
            ErrorCode.RATE_LIMITED,
            "These numbers were updated a short while ago.",
            HTTPStatus.TOO_MANY_REQUESTS,
            headers={"Retry-After": str(seconds)},
        )
    return status  # already on its way
