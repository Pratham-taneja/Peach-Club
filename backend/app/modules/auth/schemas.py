from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from app.modules.social.providers.base import Platform


class ProviderStatus(BaseModel):
    enabled: bool = Field(description="True when this platform can be used to sign up or log in right now.")


class ProvidersResponse(BaseModel):
    """What the login page needs to decide which buttons to enable (plan failsafes F1 and F3)."""

    signups_enabled: bool
    instagram: ProviderStatus
    youtube: ProviderStatus


class PendingAccount(BaseModel):
    id: str
    username: str | None


class PendingSignIn(BaseModel):
    """What is left to do before this sign-in is finished."""

    step: Literal["account", "code"] = Field(description="`account`: choose one. `code`: enter a 2FA code.")
    platform: Platform
    mode: Literal["signup", "login", "connect"]
    accounts: list[PendingAccount] = Field(description="Only for step `account`.")


class ChooseAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    account_id: str = Field(max_length=100)


class EnterCode(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str = Field(max_length=60, description="Six digits from the authenticator app, or a recovery code.")


class NextPage(BaseModel):
    next: str = Field(description="Page of the site to open now, such as `/welcome/`.")


class TwoFactorSetup(BaseModel):
    secret: str = Field(description="Setup key for the authenticator app. Shown once, valid for 10 minutes.")
    uri: str = Field(description="The same as an `otpauth://` link, which opens the app on a phone.")


class RecoveryCodes(BaseModel):
    recovery_codes: list[str] = Field(description="Shown once. Each works once.")


class Disconnect(BaseModel):
    model_config = ConfigDict(extra="forbid")

    code: str | None = Field(None, max_length=60, description="6-digit or recovery code. Needed while 2FA is on.")


class DeleteCreator(Disconnect):
    handle: str = Field(max_length=40, description="The creator's own handle, typed to confirm.")


class AccessLeft(BaseModel):
    access_left: list[Platform] = Field(
        description="Our copy is erased. On these platforms we may still be listed as an app with access: the creator "
        "can remove that in the platform's own settings."
    )
