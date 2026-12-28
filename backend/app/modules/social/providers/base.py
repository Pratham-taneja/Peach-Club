"""What every social platform provides, and the shared data types (spec section 10).

Providers only talk to the platform and return plain data. They never touch the database, sessions or requests:
sign-in (M5) and the sync worker (M6) decide what to do with the result.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from enum import StrEnum
from typing import Any, Protocol
from urllib.parse import urlsplit

from app.modules.social.metrics import MetricSummary


class Platform(StrEnum):
    INSTAGRAM = "instagram"
    YOUTUBE = "youtube"


class ErrorKind(StrEnum):
    AUTH = "auth"  # the creator must reconnect: token expired or revoked
    NO_ACCOUNT = "no_account"  # signed in, but without a YouTube channel or without sharing an Instagram account
    REJECTED = "rejected"  # this request was refused; repeating it won't help
    BAD_RESPONSE = "bad_response"  # the answer lacks something essential
    MISCONFIGURED = "misconfigured"  # our app's fault, e.g. a wrong client secret: alert, don't blame the creator
    RATE_LIMITED = "rate_limited"  # too many calls for this creator
    QUOTA_EXHAUSTED = "quota_exhausted"  # the whole app is out of budget
    UNAVAILABLE = "unavailable"  # platform down, timed out, or the circuit breaker is open


MAX_TOKEN_SECONDS = 366 * 24 * 3600  # Google's last an hour, Meta's 60 days or forever: more is a broken answer
_TRANSIENT = frozenset({ErrorKind.RATE_LIMITED, ErrorKind.QUOTA_EXHAUSTED, ErrorKind.UNAVAILABLE})


class ProviderError(Exception):
    """A platform call failed. Safe to log: carries short codes only, never a URL, a token or a response body."""

    def __init__(
        self,
        platform: Platform,
        kind: ErrorKind,
        *,
        status_code: int | None = None,
        reason: str | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(f"{platform.value} {kind.value} (status={status_code}, reason={reason})")
        self.platform = platform
        self.kind = kind
        self.status_code = status_code
        self.reason = reason
        self.retry_after = retry_after  # seconds, when known

    @property
    def auth_error(self) -> bool:
        """The account needs reconnecting. Never true for our own misconfiguration or an outage."""
        return self.kind is ErrorKind.AUTH

    @property
    def transient(self) -> bool:
        """Worth trying again later."""
        return self.kind in _TRANSIENT


@dataclass(frozen=True, slots=True)
class TokenSet:
    """Decrypted tokens, in memory only. ``repr`` hides them so they can't leak into a log or traceback."""

    access_token: str = field(repr=False)
    expires_at: datetime | None  # None: it doesn't expire (Instagram)
    refresh_token: str | None = field(default=None, repr=False)  # YouTube only
    refreshed_at: datetime | None = None
    scopes: tuple[str, ...] | None = None  # None: the platform didn't say; (): it granted nothing


@dataclass(frozen=True, slots=True)
class Profile:
    platform_user_id: str
    username: str | None = None
    display_name: str | None = None
    avatar_url: str | None = None
    followers: int | None = None  # None when hidden
    content_count: int | None = None
    lifetime_views: int | None = None  # YouTube only: Instagram has no such number
    uploads_playlist_id: str | None = None  # YouTube: where the channel's videos are listed


@dataclass(frozen=True, slots=True)
class Account:
    """An account the creator let us read. On Instagram one sign-in can share several."""

    id: str  # the ``platform_user_id`` of its profile
    username: str | None = None
    profile: Profile | None = None  # when the platform already sent it, so sign-in needn't ask again


@dataclass(frozen=True, slots=True)
class Post:
    """One of the recent posts behind the averages, for the creator's own dashboard."""

    id: str
    published_at: datetime
    format: str | None  # REELS, FEED, shorts or long
    title: str | None
    url: str | None
    image_url: str | None
    views: int | None
    likes: int | None
    comments: int | None


@dataclass(frozen=True, slots=True)
class ContentStats:
    summary: MetricSummary
    raw: dict[str, Any]  # allow-listed numbers behind the summary (plan section 6); JSON-ready, never tokens
    posts: list[Post] = field(default_factory=list)  # newest first


@dataclass(frozen=True, slots=True)
class MonthViews:
    month: date  # its first day
    views: int


@dataclass(frozen=True, slots=True)
class DemographicSet:
    audience: str  # followers, engaged or viewers
    dimension: str  # age, gender, country, city or age_gender
    data: list[dict[str, Any]]  # [{"key", "value", "pct"}], largest first


class SocialProvider(Protocol):
    platform: Platform
    required_scopes: tuple[str, ...]
    issues_refresh_tokens: bool  # if so, a new account can't be saved without one

    def authorize_url(self, state: str, *, challenge: str | None = None, consent: bool = True) -> str:
        """``challenge``: for PKCE, where the platform supports it. ``consent=False``: a returning creator may skip
        the permissions page; the platform may then send no refresh token."""
        ...

    async def exchange_code(self, code: str, *, verifier: str | None = None) -> TokenSet: ...
    def needs_refresh(self, token_set: TokenSet) -> bool: ...
    async def refresh(self, token_set: TokenSet) -> TokenSet: ...
    async def revoke(self, token_set: TokenSet) -> bool:
        """End our access at the platform. False if only the creator can, in the platform's own settings."""
        ...

    async def list_accounts(self, access_token: str) -> list[Account]:
        """At least one, or :class:`ProviderError` of kind ``NO_ACCOUNT``."""
        ...

    async def fetch_profile(self, access_token: str, account_id: str) -> Profile: ...
    async def fetch_content_stats(self, access_token: str, profile: Profile) -> ContentStats: ...
    async def fetch_demographics(self, access_token: str, profile: Profile) -> list[DemographicSet]: ...
    async def fetch_monthly_views(self, access_token: str, profile: Profile) -> list[MonthViews]:
        """What the platform can still tell, the running month included. Like audiences, missing ones never fail a
        sync."""
        ...


# --- Reading untrusted JSON: a missing or oddly typed value becomes None, never an exception -------------------


def as_dict(value: object) -> Mapping[str, Any]:
    return value if isinstance(value, dict) else {}


def as_list(value: object) -> list[Any]:
    return value if isinstance(value, list) else []


def as_text(value: object) -> str | None:
    """Non-empty text. Numbers are accepted because platforms send ids as either."""
    if isinstance(value, bool) or not isinstance(value, str | int):
        return None
    return str(value).replace("\x00", "").strip() or None  # Postgres refuses that character


def as_count(value: object) -> int | None:
    """A count of zero or more. YouTube sends counts as strings."""
    if isinstance(value, bool) or not isinstance(value, str | int | float):
        return None
    try:
        count = int(value)
    except (ValueError, OverflowError):
        return None
    return count if count >= 0 else None


MAX_TITLE = 140


def as_title(value: object) -> str | None:
    """The first line with text in it, shortened."""
    lines = (line.strip() for line in value.replace("\x00", "").splitlines()) if isinstance(value, str) else iter(())
    line = next((line for line in lines if line), None)
    return line if line is None or len(line) <= MAX_TITLE else line[: MAX_TITLE - 1].rstrip() + "…"


def as_link(value: object, *hosts: str) -> str | None:
    """An https address on one of these hosts or below them. The page links to it, so anything else is dropped."""
    if not isinstance(value, str) or len(value) > 2048:
        return None
    try:
        url = urlsplit(value)
        host = url.hostname or ""
        plain = url.port is None and url.username is None
    except ValueError:
        return None
    ours = any(host == allowed or host.endswith(f".{allowed}") for allowed in hosts)
    return value if url.scheme == "https" and plain and ours else None


def as_datetime(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=UTC)


def read_expiry(platform: Platform, body: Mapping[str, Any], now: datetime) -> datetime:
    """When a token that was just issued expires. Refuses an answer without a usable ``expires_in``."""
    seconds = as_count(body.get("expires_in"))
    if not seconds or seconds > MAX_TOKEN_SECONDS:
        raise ProviderError(platform, ErrorKind.BAD_RESPONSE, reason="bad_expires_in")
    return now + timedelta(seconds=seconds)


def require_text(platform: Platform, body: Mapping[str, Any], key: str) -> str:
    value = as_text(body.get(key))
    if value is None:
        raise ProviderError(platform, ErrorKind.BAD_RESPONSE, reason=f"missing_{key}")
    return value


def utc_now() -> datetime:
    return datetime.now(UTC)
