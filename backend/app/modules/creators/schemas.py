from __future__ import annotations

from datetime import datetime
from typing import Annotated, Literal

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


class BrandWorkInput(BaseModel):
    model_config = ConfigDict(extra="forbid")  # e.g. `checked`, which only our team sets

    brand: str = Field(max_length=300)
    url: str = Field(max_length=2000, description="A post on Instagram or YouTube.")
    year: int


class BrandWorkEntry(BaseModel):
    brand: str
    url: str = Field(description="The post's plain address, without tracking parts.")
    year: int
    checked: bool = Field(description="Our team looked at it. Until then it is only what the creator says.")


class CreatorDetails(BaseModel):
    """What the creator tells about themselves. Everything is optional."""

    city: str | None = None
    languages: list[str] = Field(default=[], description="Language codes. The first is the main language.")
    topics: list[str] = []
    style: str | None = None
    brand_work: list[BrandWorkEntry] = []
    discoverable: bool = Field(default=False, description="Brands may find this creator.")
    discoverable_since: datetime | None = None


_Text = Annotated[str, Field(max_length=1000)]  # against abuse; the real limits have their own messages


class DetailsUpdate(BaseModel):
    """Fields left out stay as they are; null or an empty list clears one."""

    model_config = ConfigDict(extra="forbid")

    city: _Text | None = Field(default=None, description="Up to 60 characters.")
    languages: list[_Text] | None = Field(default=None, max_length=50, description="Up to 5 language codes.")
    topics: list[_Text] | None = Field(default=None, max_length=50, description="Up to 8, 2 to 30 characters each.")
    style: _Text | None = Field(default=None, description="One line, up to 160 characters.")
    brand_work: list[BrandWorkInput] | None = Field(
        default=None, max_length=50, description="The whole list, up to 5. Unchanged entries stay checked."
    )
    discoverable_notice: _Text | None = Field(
        default=None,
        description="Let brands find me: the version of the explanation the creator saw and agreed to. Null: don't.",
    )


class Me(BaseModel):
    handle: str
    lanes: list[str]
    created_at: datetime
    accounts: list[ConnectedAccount]
    two_factor: TwoFactorStatus
    profile: CreatorDetails


class MeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")  # e.g. the handle, which can't change yet

    lanes: list[str] = Field(max_length=10, description="1 to 3 lanes.")
