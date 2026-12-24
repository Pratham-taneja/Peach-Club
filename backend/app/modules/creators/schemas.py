from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.social.providers.base import Platform


class HandleAvailability(BaseModel):
    handle: str
    available: bool
    reason: Literal["invalid", "reserved", "taken"] | None


class ConnectedAccount(BaseModel):
    platform: Platform
    username: str | None
    display_name: str | None
    status: str = Field(description="`active`, or something else when the creator has to connect it again.")
    last_synced_at: datetime | None


class TwoFactorStatus(BaseModel):
    enabled: bool
    recovery_codes_left: int


class Me(BaseModel):
    handle: str
    lanes: list[str]
    created_at: datetime
    accounts: list[ConnectedAccount]
    two_factor: TwoFactorStatus


class MeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")  # e.g. the handle, which can't change yet

    lanes: list[str] = Field(max_length=10, description="1 to 3 lanes.")
