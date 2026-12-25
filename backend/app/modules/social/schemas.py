from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from app.modules.social.providers.base import Platform

SyncState = Literal["first_sync", "syncing", "up_to_date", "delayed", "needs_reconnect"]


class SyncStatus(BaseModel):
    state: SyncState = Field(
        description="`first_sync`: the first numbers are on their way. `delayed`: older than they should be; "
        "we keep trying. `needs_reconnect`: the creator has to connect the account again."
    )
    last_synced_at: datetime | None
    next_sync_at: datetime | None = Field(description="Null while a sync is running or can't run.")
    can_update_at: datetime | None = Field(description='From when "Update now" works. Null if it can\'t.')


class Numbers(BaseModel):
    """Null always means "not available", never zero. Rates are fractions: 0.05 is 5%."""

    as_of: datetime
    followers: int | None
    content_count: int | None
    avg_views: float | None
    median_views: float | None
    er_by_followers: float | None
    er_by_reach: float | None = Field(description="Instagram only.")
    er_by_views: float | None = Field(description="YouTube only.")
    sample_size: int = Field(description="How many recent posts or videos the averages are from.")
    by_format: dict[str, dict[str, Any]] = Field(description="The same per format: `REELS`, `FEED`, `shorts`, `long`.")


class SocialAccountSummary(BaseModel):
    id: uuid.UUID
    platform: Platform
    username: str | None
    display_name: str | None
    avatar_url: str | None
    status: Literal["active", "needs_reconnect"]
    sync: SyncStatus
    numbers: Numbers | None = Field(description="The newest ones. Null before the first sync.")


class SocialAccounts(BaseModel):
    accounts: list[SocialAccountSummary]


class AudienceShare(BaseModel):
    key: str = Field(description="`25-34`, `female`, `IN`, a city, or `25-34|female`.")
    value: float
    pct: float = Field(description="0 to 100.")


class AudienceBreakdown(BaseModel):
    audience: Literal["followers", "engaged", "viewers"]
    dimension: Literal["age", "gender", "country", "city", "age_gender"]
    as_of: datetime
    data: list[AudienceShare] = Field(description="Largest first.")


class AccountStats(SocialAccountSummary):
    audience: list[AudienceBreakdown] = Field(description="Empty if the platform has none, e.g. too few followers.")


class HistoryPoint(BaseModel):
    day: date = Field(description="In Indian time.")
    followers: int | None
    avg_views: float | None
    er_by_followers: float | None


class History(BaseModel):
    points: list[HistoryPoint] = Field(description="At most one per day, oldest first.")
