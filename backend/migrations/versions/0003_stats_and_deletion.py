"""Syncing, disconnecting and deletion (M6, docs/M6-DESIGN.md section 7).

Revision ID: 0003
Revises: 0002
Create Date: 2026-12-25

Additions only (plan F6), so the previous release keeps working on this schema.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0003"
down_revision: str | Sequence[str] | None = "0002"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    when = postgresql.TIMESTAMP(timezone=True)
    op.alter_column("social_accounts", "access_token_enc", existing_type=sa.Text(), nullable=True)
    op.add_column("social_accounts", sa.Column("sync_priority", sa.SmallInteger(), server_default="2", nullable=False))
    op.add_column("social_accounts", sa.Column("sync_failures", sa.Integer(), server_default="0", nullable=False))
    op.add_column("social_accounts", sa.Column("sync_requested_at", when, nullable=True))
    op.add_column("social_accounts", sa.Column("sync_problem", sa.Text(), nullable=True))
    op.add_column("social_accounts", sa.Column("connected_at", when, server_default=sa.func.now(), nullable=False))
    op.add_column("social_accounts", sa.Column("delete_after", when, nullable=True))
    op.create_index(
        "ix_social_accounts_claim",
        "social_accounts",
        ["platform", sa.text("sync_priority DESC"), "next_sync_at"],
        postgresql_where=sa.text("status = 'active'"),
    )
    op.create_index(
        "ix_social_accounts_delete_after",
        "social_accounts",
        ["delete_after"],
        postgresql_where=sa.text("delete_after IS NOT NULL"),
    )

    op.add_column("creators", sa.Column("delete_after", when, nullable=True))
    op.create_index(
        "ix_creators_delete_after",
        "creators",
        ["delete_after"],
        postgresql_where=sa.text("delete_after IS NOT NULL"),
    )

    op.create_table(
        "deletion_requests",
        sa.Column("code", sa.Text(), nullable=False),
        sa.Column("kind", sa.Text(), nullable=False),
        sa.Column("platform", sa.Text(), nullable=False),
        sa.Column("request_hash", sa.Text(), nullable=False),
        sa.Column("person_id", sa.Text(), nullable=True),
        sa.Column("social_account_id", sa.UUID(), nullable=True),
        sa.Column("completed_at", when, nullable=True),
        sa.Column("created_at", when, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", when, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("code", name="pk_deletion_requests"),
        sa.UniqueConstraint("request_hash", name="uq_deletion_requests_request_hash"),
        sa.CheckConstraint("kind IN ('deauthorize', 'deletion')", name=op.f("ck_deletion_requests_kind")),
        sa.CheckConstraint("platform IN ('instagram', 'youtube')", name=op.f("ck_deletion_requests_platform")),
    )
    op.create_index(
        "ix_deletion_requests_social_account_id",
        "deletion_requests",
        ["social_account_id"],
        postgresql_where=sa.text("completed_at IS NULL"),
    )


def downgrade() -> None:
    # Rollback means deploying the previous image, never down-migrating production (plan F6).
    raise NotImplementedError("Downgrades are not supported; see docs/PLAN.md F6.")
