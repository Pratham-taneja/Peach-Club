from __future__ import annotations

from pydantic import BaseModel, Field


class ProviderStatus(BaseModel):
    enabled: bool = Field(description="True when this platform can be used to sign up or log in right now.")


class ProvidersResponse(BaseModel):
    """What the login page needs to decide which buttons to enable (plan failsafes F1 and F3)."""

    signups_enabled: bool
    instagram: ProviderStatus
    youtube: ProviderStatus
