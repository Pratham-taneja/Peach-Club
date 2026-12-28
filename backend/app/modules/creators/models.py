"""Creator accounts (spec section 5, ``creators``) and what creators tell us about themselves (docs/M8-DESIGN.md)."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    ForeignKey,
    Identity,
    Index,
    SmallInteger,
    Text,
    UniqueConstraint,
    func,
    text,
)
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


class CreatorProfile(TimestampMixin, Base):
    """What brands will search for and the platforms can't tell us. Created when the creator first saves something.

    Apart from ``creators``, which every request reads. ``profile_rules`` checks all of it first.
    """

    __tablename__ = "creator_profiles"
    __table_args__ = (
        CheckConstraint("char_length(city) BETWEEN 1 AND 60", name="city_length"),
        CheckConstraint("char_length(style) BETWEEN 1 AND 160", name="style_length"),
        CheckConstraint("cardinality(languages) <= 5", name="languages_max"),
        CheckConstraint("cardinality(topics) <= 8", name="topics_max"),
        CheckConstraint("(discoverable_since IS NULL) = (discoverable_notice IS NULL)", name="discoverable_both"),
    )

    creator_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("creators.id", ondelete="CASCADE"), primary_key=True)
    city: Mapped[str | None] = mapped_column(Text)
    languages: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))  # codes; the first is main
    topics: Mapped[list[str]] = mapped_column(ARRAY(Text), server_default=text("'{}'"))
    style: Mapped[str | None] = mapped_column(Text)
    # Brands may only ever see creators for whom this is set, and who are active with an active account.
    discoverable_since: Mapped[datetime | None]
    discoverable_notice: Mapped[str | None] = mapped_column(Text)  # version of the explanation they agreed to


class BrandWork(TimestampMixin, Base):
    """Past work for a brand, as the creator tells it. Our team checks it by hand (backend/README.md)."""

    __tablename__ = "brand_work"
    __table_args__ = (
        UniqueConstraint("creator_id", "url", name="uq_brand_work_creator_id_url"),
        CheckConstraint("position BETWEEN 0 AND 4", name="position"),
        CheckConstraint("char_length(brand) BETWEEN 1 AND 60", name="brand_length"),
        CheckConstraint("url LIKE 'https://%'", name="url_https"),
        CheckConstraint("year BETWEEN 2005 AND 2100", name="year"),
    )

    id: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    creator_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("creators.id", ondelete="CASCADE"))
    position: Mapped[int] = mapped_column(SmallInteger)
    brand: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    year: Mapped[int] = mapped_column(SmallInteger)
    checked_at: Mapped[datetime | None]  # only our team sets it; null again when the creator changes the entry
