"""Creator accounts (spec section 5, ``creators``)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, Index, Text, func, text
from sqlalchemy.dialects.postgresql import ARRAY, CITEXT, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin

CREATOR_STATUSES = ("active", "suspended", "deleted")
HANDLE_PATTERN = "^[a-z0-9](?:[a-z0-9-]{1,28}[a-z0-9])$"  # spec section 7.2; the service validates first
E164_PATTERN = r"^\+[1-9][0-9]{6,14}$"
MAX_LANES = 3


class Creator(TimestampMixin, Base):
    __tablename__ = "creators"
    __table_args__ = (
        # The service validates all of these first. The database repeats the checks that would corrupt data if
        # a bug slipped through: a non-canonical handle, too many lanes, an unknown status.
        CheckConstraint(f"handle::text ~ '{HANDLE_PATTERN}'", name="handle_format"),
        CheckConstraint(f"cardinality(lanes) <= {MAX_LANES}", name="lanes_max"),
        CheckConstraint(f"status IN {CREATOR_STATUSES}", name="status"),
        CheckConstraint(f"phone ~ '{E164_PATTERN}'", name="phone_e164"),
        Index("ix_creators_delete_after", "delete_after", postgresql_where=text("delete_after IS NOT NULL")),
    )

    id: Mapped[uuid.UUID] = mapped_column(UUID, primary_key=True, server_default=func.gen_random_uuid())
    handle: Mapped[str] = mapped_column(CITEXT, unique=True)
    lanes: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    email: Mapped[str | None] = mapped_column(CITEXT, unique=True)  # recovery login, later (OTP)
    phone: Mapped[str | None] = mapped_column(Text, unique=True)  # E.164
    status: Mapped[str] = mapped_column(Text, server_default="active")
    # Accepting the Terms at sign-up includes confirming to be 18 or older.
    terms_accepted_at: Mapped[datetime | None]
    terms_version: Mapped[str | None] = mapped_column(Text)
    delete_after: Mapped[datetime | None]  # set together with status 'deleted': when the purge erases everything
