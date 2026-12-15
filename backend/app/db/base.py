"""Declarative base shared by every ORM model.

The naming convention gives every index and constraint a predictable name, so Alembic migrations can refer to
them later (expand-only changes still need to drop an old constraint once nothing uses it).
"""

from __future__ import annotations

from datetime import datetime

from sqlalchemy import MetaData, func
from sqlalchemy.dialects.postgresql import TIMESTAMP
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

NAMING_CONVENTION = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "ck": "ck_%(table_name)s_%(constraint_name)s",
    "fk": "fk_%(table_name)s_%(column_0_name)s_%(referred_table_name)s",
    "pk": "pk_%(table_name)s",
}


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)
    # Every timestamp is timestamptz (spec section 5). SQLAlchemy reads this class attribute; it is never mutated.
    type_annotation_map = {datetime: TIMESTAMP(timezone=True)}  # noqa: RUF012


class TimestampMixin:
    """``created_at`` / ``updated_at``, set by the database clock (UTC) so app servers' clocks don't matter."""

    created_at: Mapped[datetime] = mapped_column(server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(server_default=func.now(), onupdate=func.now())
