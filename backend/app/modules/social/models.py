"""Connected social accounts, their stats history, and the provider quota ledger.

Spec section 5 tables plus plan decision D9:

- ``social_accounts.next_sync_at`` / ``sync_lease_until`` / ``sync_attempt_id``: the durable sync schedule and
  lease (plan F8). A worker claims a row by setting a lease and a fresh attempt id in one statement, and only writes
  a snapshot if the attempt id still matches, so a crashed or slow worker can never produce duplicates.
- ``provider_quota_usage``: the daily budget per provider (plan 5.1), reserved atomically *before* calling.
"""

from __future__ import annotations

import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Any

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    Date,
    ForeignKey,
    Identity,
    Index,
    Integer,
    Numeric,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin

PLATFORMS = ("instagram", "youtube")
ACCOUNT_STATUSES = ("active", "needs_reconnect", "revoked")
AUDIENCES = ("followers", "engaged", "viewers")
DIMENSIONS = ("age", "gender", "country", "city", "age_gender")


class SocialAccount(TimestampMixin, Base):
    __tablename__ = "social_accounts"
    __table_args__ = (
        UniqueConstraint("platform", "platform_user_id"),  # the same account can't be claimed twice
        CheckConstraint(f"platform IN {PLATFORMS}", name="platform"),
        CheckConstraint(f"status IN {ACCOUNT_STATUSES}", name="status"),
        # The scheduler's claim query (plan F8): due, active accounts, most overdue first.
        Index("ix_social_accounts_due", "next_sync_at", postgresql_where=text("status = 'active'")),
        # refresh_expiring_tokens (spec section 11) scans by expiry.
        Index("ix_social_accounts_token_expiry", "token_expires_at", postgresql_where=text("status = 'active'")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=func.gen_random_uuid())
    creator_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("creators.id", ondelete="CASCADE"), index=True)
    platform: Mapped[str] = mapped_column(Text)
    platform_user_id: Mapped[str] = mapped_column(Text)
    username: Mapped[str | None] = mapped_column(Text)
    display_name: Mapped[str | None] = mapped_column(Text)
    avatar_url: Mapped[str | None] = mapped_column(Text)
    # Always ciphertext from TokenCipher (spec section 8.3, M3). Never put these in a response schema.
    access_token_enc: Mapped[str] = mapped_column(Text)
    refresh_token_enc: Mapped[str | None] = mapped_column(Text)
    token_expires_at: Mapped[datetime | None]
    token_refreshed_at: Mapped[datetime] = mapped_column(server_default=func.now())
    scopes: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    status: Mapped[str] = mapped_column(Text, server_default="active")
    last_synced_at: Mapped[datetime | None]
    # Durable sync schedule and lease (D9, plan F8).
    next_sync_at: Mapped[datetime] = mapped_column(server_default=func.now())
    sync_lease_until: Mapped[datetime | None]
    sync_attempt_id: Mapped[uuid.UUID | None] = mapped_column(UUID)


class MetricSnapshot(Base):
    """Append-only: one row per successful sync, which builds the stats history."""

    __tablename__ = "metric_snapshots"
    __table_args__ = (Index("ix_metric_snapshots_account_captured", "social_account_id", text("captured_at DESC")),)

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    social_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("social_accounts.id", ondelete="CASCADE"))
    captured_at: Mapped[datetime] = mapped_column(server_default=func.now())
    followers: Mapped[int | None] = mapped_column(Integer)  # null when the platform hides it
    content_count: Mapped[int | None] = mapped_column(Integer)
    avg_views: Mapped[Decimal | None] = mapped_column(Numeric)
    median_views: Mapped[Decimal | None] = mapped_column(Numeric)
    er_by_followers: Mapped[Decimal | None] = mapped_column(Numeric)  # fraction: 0.05 = 5%
    er_by_reach: Mapped[Decimal | None] = mapped_column(Numeric)  # Instagram only
    er_by_views: Mapped[Decimal | None] = mapped_column(Numeric)  # YouTube only
    sample_size: Mapped[int] = mapped_column(Integer)
    by_format: Mapped[dict[str, Any]] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # An allow-listed subset of the platform response, never tokens (plan section 6).
    raw: Mapped[dict[str, Any] | None] = mapped_column(JSONB)


class AudienceDemographic(Base):
    """Append-only audience breakdowns, one row per (sync, audience, dimension)."""

    __tablename__ = "audience_demographics"
    __table_args__ = (
        CheckConstraint(f"audience IN {AUDIENCES}", name="audience"),
        CheckConstraint(f"dimension IN {DIMENSIONS}", name="dimension"),
        # Serves "latest row per (audience, dimension)" with DISTINCT ON (plan section 5) as well as the spec's
        # "newest first for an account" reads.
        Index(
            "ix_audience_demographics_latest", "social_account_id", "audience", "dimension", text("captured_at DESC")
        ),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    social_account_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("social_accounts.id", ondelete="CASCADE"))
    captured_at: Mapped[datetime] = mapped_column(server_default=func.now())
    audience: Mapped[str] = mapped_column(Text)
    dimension: Mapped[str] = mapped_column(Text)
    # [{"key": "25-34", "value": 1234, "pct": 41.2}, ...], sorted by value, descending.
    data: Mapped[list[dict[str, Any]]] = mapped_column(JSONB)


class ProviderQuotaUsage(Base):
    """Units spent per provider, budget bucket and provider day (plan 5.1).

    ``bucket`` is ``"app"`` for app-wide budgets (YouTube Data API) or an account id for per-token budgets
    (Instagram). ``quota_day`` is the provider's own day (Google resets at midnight Pacific). Workers reserve with
    one conditional ``UPDATE ... WHERE units_used + :cost <= :limit`` before each call (M6).
    """

    __tablename__ = "provider_quota_usage"
    __table_args__ = (
        CheckConstraint(f"provider IN {PLATFORMS}", name="provider"),
        CheckConstraint("units_used >= 0", name="units_used_non_negative"),
    )

    provider: Mapped[str] = mapped_column(Text, primary_key=True)
    bucket: Mapped[str] = mapped_column(Text, primary_key=True)
    quota_day: Mapped[date] = mapped_column(Date, primary_key=True)
    units_used: Mapped[int] = mapped_column(Integer, server_default="0")
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
