"""One sync: read an account's numbers from the platform and save them (docs/M6-DESIGN.md section 2).

The account was claimed before (``schedule.claim``). No database connection is held while the platform is called, and
every write checks that the claim still stands, so a creator who disconnects or signs in meanwhile always wins.
"""

from __future__ import annotations

import asyncio
import random
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import timedelta
from decimal import Decimal
from enum import StrEnum
from typing import Any

import structlog
from sqlalchemy import delete, func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import DataError, DBAPIError, IntegrityError, ProgrammingError
from sqlalchemy.exc import TimeoutError as PoolTimeout
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.crypto import TokenCipher
from app.core.errors import DependencyUnavailableError
from app.modules.social import removal, schedule
from app.modules.social.metrics import MetricSummary
from app.modules.social.models import AccountPost, AudienceDemographic, MetricSnapshot, MonthlyViews, SocialAccount
from app.modules.social.providers.base import (
    ContentStats,
    DemographicSet,
    ErrorKind,
    MonthViews,
    Platform,
    Post,
    Profile,
    ProviderError,
    SocialProvider,
    TokenSet,
)
from app.modules.social.schedule import Claim, Sessions
from app.modules.social.tokens import token_columns

log = structlog.get_logger(__name__)

TIMEOUT_SECONDS = 5 * 60.0  # for everything together; the lease is much longer
YOUTUBE_UNITS = 3  # one sync: channel, playlist, videos
FIRST_SYNC_SHARE = 0.3  # of the YouTube budget, kept for creators who just joined

# If more accounts than this lose access within an hour, the mistake is the platform's or ours, not the creators'.
WAVE_MINIMUM = 20
WAVE_SHARE = 0.05

_EVERY_DAY = timedelta(days=1)
_AN_HOUR = timedelta(hours=1)
_BACKOFF = (timedelta(minutes=5), timedelta(minutes=15), _AN_HOUR, timedelta(hours=4))
_FAILURES_TO_LOSE_PRIORITY = 3
_GENDERS = {"F": "female", "female": "female", "M": "male", "male": "male"}


class Result(StrEnum):
    SAVED = "saved"
    FAILED = "failed"
    WITHDRAWN = "withdrawn"  # access refused twice: the creator has to connect again
    NO_QUOTA = "no_quota"
    SUPERSEDED = "superseded"  # disconnected, connected again or claimed by another worker meanwhile


@dataclass(frozen=True, slots=True)
class SyncContext:
    settings: Settings
    providers: Mapping[Platform, SocialProvider]
    db: Sessions
    cipher: TokenCipher


@dataclass(frozen=True, slots=True)
class _Numbers:
    profile: Profile
    content: ContentStats
    demographics: list[DemographicSet]
    months: list[MonthViews]


async def sync_account(ctx: SyncContext, claim: Claim) -> Result:
    """Raises only if the database is away; the account is then claimed again when its lease ends."""
    try:
        if not await _reserve(ctx, claim):
            return await _out_of_quota(ctx, claim)
        numbers = await _fetch_in_time(ctx, claim)
        result = Result.SAVED if numbers and await _save(ctx, claim, numbers) else Result.SUPERSEDED
    except ProviderError as error:
        result = await _failed(ctx, claim, error.kind, error.retry_after)
    except asyncio.CancelledError:  # the worker is stopping: another one can take over at once
        await schedule.write(ctx.db, claim, **schedule.FINISHED)
        raise
    except Exception as error:
        if _database_is_away(error):  # not this account's fault
            raise
        log.error("sync_crashed", account_id=str(claim.id), exc_info=error)
        result = await _failed(ctx, claim, None)
    log.info("sync_finished", account_id=str(claim.id), platform=claim.platform.value, result=result.value)
    return result


# --- Quota --------------------------------------------------------------------------------------------------------


async def _reserve(ctx: SyncContext, claim: Claim) -> bool:
    if claim.platform is not Platform.YOUTUBE:
        return True  # Instagram limits calls per account, and one account is synced once an hour at most
    budget = ctx.settings.yt_daily_units
    limit = budget if claim.first else int(budget * (1 - FIRST_SYNC_SHARE))
    return await schedule.reserve(ctx.db, claim.platform, YOUTUBE_UNITS, limit=limit)


async def _out_of_quota(ctx: SyncContext, claim: Claim) -> Result:
    """Try again on Google's next day. Spread over 3 hours, so not everything starts at midnight."""
    when = schedule.next_google_day() + timedelta(seconds=random.uniform(0, 3 * 3600))  # noqa: S311
    changed = await schedule.write(
        ctx.db, claim, next_sync_at=when, sync_problem=ErrorKind.QUOTA_EXHAUSTED.value, **schedule.FINISHED
    )
    log.warning("sync_out_of_quota", platform=claim.platform.value, first=claim.first)
    return Result.NO_QUOTA if changed else Result.SUPERSEDED


# --- Reading ------------------------------------------------------------------------------------------------------


async def _fetch_in_time(ctx: SyncContext, claim: Claim) -> _Numbers | None:
    try:
        async with asyncio.timeout(TIMEOUT_SECONDS):
            return await _fetch(ctx, claim)
    except TimeoutError:
        raise ProviderError(claim.platform, ErrorKind.UNAVAILABLE, reason="too_slow") from None


async def _fetch(ctx: SyncContext, claim: Claim) -> _Numbers | None:
    """None if the account changed while its tokens were being refreshed."""
    provider = ctx.providers.get(claim.platform)
    if provider is None:
        raise ProviderError(claim.platform, ErrorKind.MISCONFIGURED, reason="not_configured")
    if claim.access_token_enc is None:
        raise ProviderError(claim.platform, ErrorKind.AUTH, reason="no_token")
    tokens = TokenSet(
        ctx.cipher.decrypt(claim.access_token_enc),
        expires_at=claim.token_expires_at,
        refresh_token=ctx.cipher.decrypt(claim.refresh_token_enc) if claim.refresh_token_enc else None,
    )
    if provider.needs_refresh(tokens):
        tokens = await provider.refresh(tokens)
        if not await schedule.write(ctx.db, claim, **token_columns(tokens, ctx.cipher)):
            return None
    profile = await provider.fetch_profile(tokens.access_token, claim.platform_user_id)
    content = await provider.fetch_content_stats(tokens.access_token, profile)
    demographics = await provider.fetch_demographics(tokens.access_token, profile)
    months = await provider.fetch_monthly_views(tokens.access_token, profile)
    return _Numbers(profile, content, demographics, months)


# --- Saving -------------------------------------------------------------------------------------------------------


async def _save(ctx: SyncContext, claim: Claim, numbers: _Numbers) -> bool:
    """All or nothing, in one transaction."""
    profile, summary = numbers.profile, numbers.content.summary
    if claim.platform is Platform.YOUTUBE and not ctx.settings.yt_reporting_terms_accepted:
        summary = MetricSummary(sample_size=0)  # our own calculations need YouTube's extra terms (section 6)
    async with ctx.db() as db:
        ours = await schedule.write_in(
            db,
            claim,
            username=profile.username,
            display_name=profile.display_name,
            avatar_url=profile.avatar_url,
            last_synced_at=func.now(),
            next_sync_at=schedule.after(_EVERY_DAY + random.uniform(-1, 1) * _AN_HOUR),  # noqa: S311
            sync_priority=schedule.ROUTINE,
            sync_failures=0,
            sync_problem=None,
            **schedule.FINISHED,
        )
        if not ours:
            return False
        db.add(
            MetricSnapshot(
                social_account_id=claim.id,
                followers=profile.followers,
                content_count=profile.content_count,
                avg_views=_rounded(summary.avg_views),
                median_views=_rounded(summary.median_views),
                er_by_followers=_rounded(summary.er_by_followers),
                er_by_reach=_rounded(summary.er_by_reach),
                er_by_views=_rounded(summary.er_by_views),
                sample_size=summary.sample_size,
                by_format=summary.by_format,
                lifetime_views=profile.lifetime_views,
            )
        )
        db.add_all(
            AudienceDemographic(
                social_account_id=claim.id, audience=item.audience, dimension=item.dimension, data=_common_labels(item)
            )
            for item in numbers.demographics
        )
        await _save_posts(db, claim, numbers.content.posts)
        await _save_months(db, claim, numbers.months)
        await db.commit()
    return True


async def _save_posts(db: AsyncSession, claim: Claim, posts: list[Post]) -> None:
    await db.execute(delete(AccountPost).where(AccountPost.social_account_id == claim.id))
    names = ("published_at", "format", "title", "url", "image_url", "views", "likes", "comments")
    rows = {post.id: {name: getattr(post, name) for name in names} for post in posts}  # each id once
    db.add_all(AccountPost(social_account_id=claim.id, post_id=post_id, **row) for post_id, row in rows.items())


async def _save_months(db: AsyncSession, claim: Claim, months: list[MonthViews]) -> None:
    """Months the platform no longer reports stay as they were."""
    views = {item.month: item.views for item in months}
    if not views:
        return
    new = insert(MonthlyViews).values(
        [{"social_account_id": claim.id, "month": month, "views": count} for month, count in views.items()]
    )
    await db.execute(
        new.on_conflict_do_update(
            index_elements=[MonthlyViews.social_account_id, MonthlyViews.month],
            set_={"views": new.excluded.views, "captured_at": func.now()},
        )
    )


def _rounded(value: float | None) -> Decimal | None:
    return None if value is None else Decimal(str(round(value, 6)))


def _common_labels(item: DemographicSet) -> list[dict[str, Any]]:
    """Instagram says F, M and U, YouTube female, male and user_specified. The site gets one set of names."""
    if item.dimension != "gender":
        return item.data
    return [row | {"key": _GENDERS.get(row["key"], "other")} for row in item.data]


# --- Failures -----------------------------------------------------------------------------------------------------


def _database_is_away(error: Exception) -> bool:
    """And not: the database refuses what we send. That is our bug, and must not be retried at full speed."""
    refused = isinstance(error, IntegrityError | DataError | ProgrammingError)
    return isinstance(error, DependencyUnavailableError | OSError | PoolTimeout | DBAPIError) and not refused


async def _failed(ctx: SyncContext, claim: Claim, kind: ErrorKind | None, retry_after: float | None = None) -> Result:
    """``kind`` is None for an error in our own code. The last good numbers stay visible."""
    if kind is ErrorKind.QUOTA_EXHAUSTED and claim.platform is Platform.YOUTUBE:
        return await _out_of_quota(ctx, claim)
    if kind is ErrorKind.AUTH and claim.problem == ErrorKind.AUTH.value and not await _is_wave(ctx, claim.platform):
        withdrawn = await schedule.write(
            ctx.db,
            claim,
            **removal.WITHDRAWN,
        )
        return Result.WITHDRAWN if withdrawn else Result.SUPERSEDED

    ours = kind is ErrorKind.MISCONFIGURED
    failures = claim.failures if ours else claim.failures + 1
    values: dict[str, Any] = {"sync_failures": failures, "sync_problem": kind.value if kind else "internal"}
    if failures >= _FAILURES_TO_LOSE_PRIORITY:
        values["sync_priority"] = schedule.ROUTINE
    wait = _wait(kind, claim.failures, retry_after) * random.uniform(0.8, 1.2)  # noqa: S311 - spreads the retries
    changed = await schedule.write(ctx.db, claim, next_sync_at=schedule.after(wait), **values, **schedule.FINISHED)
    return Result.FAILED if changed else Result.SUPERSEDED


def _wait(kind: ErrorKind | None, failures: int, retry_after: float | None) -> timedelta:
    if kind in {ErrorKind.AUTH, ErrorKind.MISCONFIGURED}:
        return _AN_HOUR
    passes_by_itself = kind in {ErrorKind.UNAVAILABLE, ErrorKind.RATE_LIMITED, ErrorKind.QUOTA_EXHAUSTED}
    longest = _BACKOFF[-1] if passes_by_itself else _EVERY_DAY
    wait = _BACKOFF[failures] if failures < len(_BACKOFF) else longest
    asked = timedelta(seconds=min(retry_after or 0, _EVERY_DAY.total_seconds()))
    return max(wait, asked)


async def _is_wave(ctx: SyncContext, platform: Platform) -> bool:
    on_platform = SocialAccount.platform == platform.value
    just_withdrawn = select(func.count()).where(
        on_platform,
        SocialAccount.status == "needs_reconnect",
        SocialAccount.delete_after > schedule.after(removal.GRACE - _AN_HOUR),
    )
    async with ctx.db() as db:
        lost = await db.scalar(just_withdrawn) or 0
        if lost < WAVE_MINIMUM:
            return False
        active = await db.scalar(select(func.count()).where(on_platform, SocialAccount.status == "active")) or 0
    if lost < active * WAVE_SHARE:
        return False
    log.error("sync_too_many_refused", platform=platform.value, lost=lost, active=active)  # alert on this
    return True
