"""Two-factor authentication (docs/M5-DESIGN.md section 4). A row exists only while a creator has it turned on."""

from __future__ import annotations

import uuid

from sqlalchemy import BigInteger, ForeignKey, Text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base, TimestampMixin


class CreatorTwoFactor(TimestampMixin, Base):
    __tablename__ = "creator_two_factor"

    creator_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("creators.id", ondelete="CASCADE"), primary_key=True)
    secret_enc: Mapped[str] = mapped_column(Text)  # ciphertext from TokenCipher; never in a response
    last_used_step: Mapped[int] = mapped_column(BigInteger)  # codes up to this 30-second step no longer work
    recovery_code_hashes: Mapped[list[str]] = mapped_column(ARRAY(Text))  # each is removed when used
