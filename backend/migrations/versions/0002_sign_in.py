"""Sign-in (M5): accepted Terms on creators, and two-factor authentication.

Revision ID: 0002
Revises: 0001
Create Date: 2026-12-24

Additions only (plan F6), so the previous release keeps working on this schema.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0002"
down_revision: str | Sequence[str] | None = "0001"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("creators", sa.Column("terms_accepted_at", postgresql.TIMESTAMP(timezone=True), nullable=True))
    op.add_column("creators", sa.Column("terms_version", sa.Text(), nullable=True))

    op.create_table(
        "creator_two_factor",
        sa.Column("creator_id", sa.UUID(), nullable=False),
        sa.Column("secret_enc", sa.Text(), nullable=False),
        sa.Column("last_used_step", sa.BigInteger(), nullable=False),
        sa.Column("recovery_code_hashes", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("created_at", postgresql.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", postgresql.TIMESTAMP(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("creator_id", name="pk_creator_two_factor"),
        sa.ForeignKeyConstraint(
            ["creator_id"], ["creators.id"], name="fk_creator_two_factor_creator_id_creators", ondelete="CASCADE"
        ),
    )


def downgrade() -> None:
    # Rollback means deploying the previous image, never down-migrating production (plan F6).
    raise NotImplementedError("Downgrades are not supported; see docs/PLAN.md F6.")
