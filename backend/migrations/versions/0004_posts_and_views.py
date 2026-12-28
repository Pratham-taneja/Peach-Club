"""Recent posts, views per month and lifetime views (creator dashboard).

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-28

Additions only (plan F6), so the previous release keeps working on this schema.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0004"
down_revision: str | Sequence[str] | None = "0003"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    when = postgresql.TIMESTAMP(timezone=True)
    op.add_column("metric_snapshots", sa.Column("lifetime_views", sa.BigInteger(), nullable=True))
    op.create_table(
        "account_posts",
        sa.Column("social_account_id", sa.UUID(), nullable=False),
        sa.Column("post_id", sa.Text(), nullable=False),
        sa.Column("captured_at", when, server_default=sa.func.now(), nullable=False),
        sa.Column("published_at", when, nullable=False),
        sa.Column("format", sa.Text(), nullable=True),
        sa.Column("title", sa.Text(), nullable=True),
        sa.Column("url", sa.Text(), nullable=True),
        sa.Column("image_url", sa.Text(), nullable=True),
        sa.Column("views", sa.BigInteger(), nullable=True),
        sa.Column("likes", sa.BigInteger(), nullable=True),
        sa.Column("comments", sa.BigInteger(), nullable=True),
        sa.PrimaryKeyConstraint("social_account_id", "post_id", name="pk_account_posts"),
        sa.ForeignKeyConstraint(
            ["social_account_id"],
            ["social_accounts.id"],
            name="fk_account_posts_social_account_id_social_accounts",
            ondelete="CASCADE",
        ),
    )
    op.create_table(
        "monthly_views",
        sa.Column("social_account_id", sa.UUID(), nullable=False),
        sa.Column("month", sa.Date(), nullable=False),
        sa.Column("views", sa.BigInteger(), nullable=False),
        sa.Column("captured_at", when, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("social_account_id", "month", name="pk_monthly_views"),
        sa.ForeignKeyConstraint(
            ["social_account_id"],
            ["social_accounts.id"],
            name="fk_monthly_views_social_account_id_social_accounts",
            ondelete="CASCADE",
        ),
        sa.CheckConstraint("extract(day from month) = 1", name=op.f("ck_monthly_views_first_day")),
        sa.CheckConstraint("views >= 0", name=op.f("ck_monthly_views_views_non_negative")),
    )


def downgrade() -> None:
    # Rollback means deploying the previous image, never down-migrating production (plan F6).
    raise NotImplementedError("Downgrades are not supported; see docs/PLAN.md F6.")
