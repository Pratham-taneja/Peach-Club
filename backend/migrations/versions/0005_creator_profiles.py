"""What creators tell us about themselves, and their past brand work (M8).

Revision ID: 0005
Revises: 0004
Create Date: 2026-12-28

Additions only (plan F6), so the previous release keeps working on this schema.
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "0005"
down_revision: str | Sequence[str] | None = "0004"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    when = postgresql.TIMESTAMP(timezone=True)
    texts = postgresql.ARRAY(sa.Text())
    op.create_table(
        "creator_profiles",
        sa.Column("creator_id", sa.UUID(), nullable=False),
        sa.Column("city", sa.Text(), nullable=True),
        sa.Column("languages", texts, server_default=sa.text("'{}'"), nullable=False),
        sa.Column("topics", texts, server_default=sa.text("'{}'"), nullable=False),
        sa.Column("style", sa.Text(), nullable=True),
        sa.Column("discoverable_since", when, nullable=True),
        sa.Column("discoverable_notice", sa.Text(), nullable=True),
        sa.Column("created_at", when, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", when, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("creator_id", name="pk_creator_profiles"),
        sa.ForeignKeyConstraint(
            ["creator_id"], ["creators.id"], name="fk_creator_profiles_creator_id_creators", ondelete="CASCADE"
        ),
        sa.CheckConstraint("char_length(city) BETWEEN 1 AND 60", name=op.f("ck_creator_profiles_city_length")),
        sa.CheckConstraint("char_length(style) BETWEEN 1 AND 160", name=op.f("ck_creator_profiles_style_length")),
        sa.CheckConstraint("cardinality(languages) <= 5", name=op.f("ck_creator_profiles_languages_max")),
        sa.CheckConstraint("cardinality(topics) <= 8", name=op.f("ck_creator_profiles_topics_max")),
        sa.CheckConstraint(
            "(discoverable_since IS NULL) = (discoverable_notice IS NULL)",
            name=op.f("ck_creator_profiles_discoverable_both"),
        ),
    )
    op.create_table(
        "brand_work",
        sa.Column("id", sa.BigInteger(), sa.Identity(), nullable=False),
        sa.Column("creator_id", sa.UUID(), nullable=False),
        sa.Column("position", sa.SmallInteger(), nullable=False),
        sa.Column("brand", sa.Text(), nullable=False),
        sa.Column("url", sa.Text(), nullable=False),
        sa.Column("year", sa.SmallInteger(), nullable=False),
        sa.Column("checked_at", when, nullable=True),
        sa.Column("created_at", when, server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", when, server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_brand_work"),
        sa.UniqueConstraint("creator_id", "url", name="uq_brand_work_creator_id_url"),
        sa.ForeignKeyConstraint(
            ["creator_id"], ["creators.id"], name="fk_brand_work_creator_id_creators", ondelete="CASCADE"
        ),
        sa.CheckConstraint("position BETWEEN 0 AND 4", name=op.f("ck_brand_work_position")),
        sa.CheckConstraint("char_length(brand) BETWEEN 1 AND 60", name=op.f("ck_brand_work_brand_length")),
        sa.CheckConstraint("url LIKE 'https://%'", name=op.f("ck_brand_work_url_https")),
        sa.CheckConstraint("year BETWEEN 2005 AND 2100", name=op.f("ck_brand_work_year")),
    )


def downgrade() -> None:
    # Rollback means deploying the previous image, never down-migrating production (plan F6).
    raise NotImplementedError("Downgrades are not supported; see docs/PLAN.md F6.")
