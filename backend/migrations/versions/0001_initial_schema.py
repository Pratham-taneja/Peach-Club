"""Initial schema: creators, social accounts, stats history, kill switches, provider quota ledger.

Revision ID: 0001
Revises:
Create Date: 2026-12-15

Spec section 5 plus plan decision D9. A test compares this migration with the ORM models, so they can't drift.
Constraint names are final (``op.f``): the metadata naming convention must not prefix them again.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0001"
down_revision: str | Sequence[str] | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

FLAGS = ("signups_enabled", "instagram_enabled", "youtube_enabled", "sync_enabled")


def _timestamps() -> list[sa.Column[object]]:
    return [
        sa.Column("created_at", postgresql.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", postgresql.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
    ]


def upgrade() -> None:
    op.execute("CREATE EXTENSION IF NOT EXISTS pgcrypto")
    op.execute("CREATE EXTENSION IF NOT EXISTS citext")

    op.create_table(
        "creators",
        sa.Column("id", sa.UUID(), server_default=sa.func.gen_random_uuid(), nullable=False),
        sa.Column("handle", postgresql.CITEXT(), nullable=False),
        sa.Column("lanes", postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("email", postgresql.CITEXT(), nullable=True),
        sa.Column("phone", sa.Text(), nullable=True),
        sa.Column("status", sa.Text(), server_default="active", nullable=False),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_creators"),
        sa.UniqueConstraint("handle", name="uq_creators_handle"),
        sa.UniqueConstraint("email", name="uq_creators_email"),
        sa.UniqueConstraint("phone", name="uq_creators_phone"),
        sa.CheckConstraint(
            "handle::text ~ '^[a-z0-9](?:[a-z0-9-]{1,28}[a-z0-9])$'", name=op.f("ck_creators_handle_format")
        ),
        sa.CheckConstraint("cardinality(lanes) <= 3", name=op.f("ck_creators_lanes_max")),
        sa.CheckConstraint("status IN ('active', 'suspended', 'deleted')", name=op.f("ck_creators_status")),
        sa.CheckConstraint(r"phone ~ '^\+[1-9][0-9]{6,14}$'", name=op.f("ck_creators_phone_e164")),
    )

    op.create_table(
        "social_accounts",
        sa.Column("id", sa.UUID(), server_default=sa.func.gen_random_uuid(), nullable=False),
        sa.Column("creator_id", sa.UUID(), nullable=False),
        sa.Column("platform", sa.Text(), nullable=False),
        sa.Column("platform_user_id", sa.Text(), nullable=False),
        sa.Column("username", sa.Text(), nullable=True),
        sa.Column("display_name", sa.Text(), nullable=True),
        sa.Column("avatar_url", sa.Text(), nullable=True),
        sa.Column("access_token_enc", sa.Text(), nullable=False),
        sa.Column("refresh_token_enc", sa.Text(), nullable=True),
        sa.Column("token_expires_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column(
            "token_refreshed_at", postgresql.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("scopes", postgresql.ARRAY(sa.Text()), server_default=sa.text("'{}'"), nullable=False),
        sa.Column("status", sa.Text(), server_default="active", nullable=False),
        sa.Column("last_synced_at", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("next_sync_at", postgresql.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("sync_lease_until", postgresql.TIMESTAMP(timezone=True), nullable=True),
        sa.Column("sync_attempt_id", sa.UUID(), nullable=True),
        *_timestamps(),
        sa.PrimaryKeyConstraint("id", name="pk_social_accounts"),
        sa.ForeignKeyConstraint(
            ["creator_id"], ["creators.id"], name="fk_social_accounts_creator_id_creators", ondelete="CASCADE"
        ),
        sa.UniqueConstraint("platform", "platform_user_id", name="uq_social_accounts_platform_platform_user_id"),
        sa.CheckConstraint("platform IN ('instagram', 'youtube')", name=op.f("ck_social_accounts_platform")),
        sa.CheckConstraint(
            "status IN ('active', 'needs_reconnect', 'revoked')", name=op.f("ck_social_accounts_status")
        ),
    )
    op.create_index("ix_social_accounts_creator_id", "social_accounts", ["creator_id"])
    op.create_index(
        "ix_social_accounts_due", "social_accounts", ["next_sync_at"], postgresql_where=sa.text("status = 'active'")
    )
    op.create_index(
        "ix_social_accounts_token_expiry",
        "social_accounts",
        ["token_expires_at"],
        postgresql_where=sa.text("status = 'active'"),
    )

    op.create_table(
        "metric_snapshots",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("social_account_id", sa.UUID(), nullable=False),
        sa.Column("captured_at", postgresql.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("followers", sa.Integer(), nullable=True),
        sa.Column("content_count", sa.Integer(), nullable=True),
        sa.Column("avg_views", sa.Numeric(), nullable=True),
        sa.Column("median_views", sa.Numeric(), nullable=True),
        sa.Column("er_by_followers", sa.Numeric(), nullable=True),
        sa.Column("er_by_reach", sa.Numeric(), nullable=True),
        sa.Column("er_by_views", sa.Numeric(), nullable=True),
        sa.Column("sample_size", sa.Integer(), nullable=False),
        sa.Column("by_format", postgresql.JSONB(), server_default=sa.text("'{}'::jsonb"), nullable=False),
        sa.Column("raw", postgresql.JSONB(), nullable=True),
        sa.PrimaryKeyConstraint("id", name="pk_metric_snapshots"),
        sa.ForeignKeyConstraint(
            ["social_account_id"],
            ["social_accounts.id"],
            name="fk_metric_snapshots_social_account_id_social_accounts",
            ondelete="CASCADE",
        ),
    )
    op.create_index(
        "ix_metric_snapshots_account_captured",
        "metric_snapshots",
        ["social_account_id", sa.text("captured_at DESC")],
    )

    op.create_table(
        "audience_demographics",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("social_account_id", sa.UUID(), nullable=False),
        sa.Column("captured_at", postgresql.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("audience", sa.Text(), nullable=False),
        sa.Column("dimension", sa.Text(), nullable=False),
        sa.Column("data", postgresql.JSONB(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_audience_demographics"),
        sa.ForeignKeyConstraint(
            ["social_account_id"],
            ["social_accounts.id"],
            name="fk_audience_demographics_social_account_id_social_accounts",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint(
            "audience IN ('followers', 'engaged', 'viewers')", name=op.f("ck_audience_demographics_audience")
        ),
        sa.CheckConstraint(
            "dimension IN ('age', 'gender', 'country', 'city', 'age_gender')",
            name=op.f("ck_audience_demographics_dimension"),
        ),
    )
    op.create_index(
        "ix_audience_demographics_latest",
        "audience_demographics",
        ["social_account_id", "audience", "dimension", sa.text("captured_at DESC")],
    )

    op.create_table(
        "feature_flags",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("enabled", sa.Boolean(), nullable=False),
        sa.Column("note", sa.Text(), nullable=True),
        sa.Column("updated_at", postgresql.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("name", name="pk_feature_flags"),
        sa.CheckConstraint(
            "name IN ('signups_enabled', 'instagram_enabled', 'youtube_enabled', 'sync_enabled')",
            name=op.f("ck_feature_flags_name"),
        ),
    )
    flags = sa.table("feature_flags", sa.column("name", sa.Text()), sa.column("enabled", sa.Boolean()))
    op.bulk_insert(flags, [{"name": name, "enabled": True} for name in FLAGS])

    op.create_table(
        "provider_quota_usage",
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("bucket", sa.Text(), nullable=False),
        sa.Column("quota_day", sa.Date(), nullable=False),
        sa.Column("units_used", sa.Integer(), server_default="0", nullable=False),
        sa.Column("updated_at", postgresql.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("provider", "bucket", "quota_day", name="pk_provider_quota_usage"),
        sa.CheckConstraint("provider IN ('instagram', 'youtube')", name=op.f("ck_provider_quota_usage_provider")),
        sa.CheckConstraint("units_used >= 0", name=op.f("ck_provider_quota_usage_units_used_non_negative")),
    )

    # Narrow the app role below plain DML (it gets DML on new tables through default privileges, db_roles.sql):
    # kill switches are changed by operators only, and stats history is append-only.
    op.execute(
        """
        DO $$
        BEGIN
            IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'peachclub_app') THEN
                REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON feature_flags FROM peachclub_app;
                REVOKE UPDATE ON metric_snapshots, audience_demographics FROM peachclub_app;
            END IF;
        END
        $$;
        """
    )


def downgrade() -> None:
    # Rollback means deploying the previous image, never down-migrating production (plan F6).
    raise NotImplementedError("Downgrades are not supported; see docs/PLAN.md F6.")
