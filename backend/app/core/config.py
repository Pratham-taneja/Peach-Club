"""Application settings, read from the environment only (spec section 3.6).

Every environment-specific value lives here. Validation runs once at startup, so a misconfigured deploy fails
fast with a clear message instead of misbehaving under traffic.
"""

from __future__ import annotations

import base64
import binascii
import ipaddress
from enum import StrEnum
from functools import lru_cache
from typing import Annotated, Self
from urllib.parse import urlsplit

from pydantic import Field, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

DEFAULT_RESERVED_HANDLES = (
    "admin,api,app,auth,login,signup,logout,support,help,peachclub,peach,brands,brand,creator,creators,"
    "settings,me,www,about,terms,privacy"
)
DEFAULT_LANES = "beauty,fashion,lifestyle,food,tech,fitness,comedy,travel"

_PLATFORM_SETTINGS = {
    "instagram": ("ig_app_id", "ig_app_secret", "ig_config_id", "ig_redirect_uri"),
    "youtube": ("google_client_id", "google_client_secret", "google_redirect_uri"),
}
_LOCAL_HOSTS = frozenset({"localhost", "127.0.0.1", "::1"})


def _origin(url: str) -> str:
    parts = urlsplit(url.strip())
    return f"{parts.scheme.lower()}://{parts.netloc.lower()}"


def frontend_api_layout_problem(
    frontend_url: str, api_base_url: str, cors_origins: list[str], allowed_hosts: list[str]
) -> str | None:
    """Why this production site/API layout would fail in browsers, or None if it works.

    Two layouts are supported (docs/hosting-requirements.md):
    - one domain: the site and ``/api`` on the same origin (e.g. behind CloudFront);
    - split: the site on ``peachclub.live`` and the API on ``api.peachclub.live``.

    The split layout only works if the API is a subdomain of the site's domain: the session cookie is
    ``SameSite=Lax`` and host-only, so browsers send it with the site's API calls only when both are the same site.
    """
    for name, url in (
        ("FRONTEND_URL", frontend_url),
        ("API_BASE_URL", api_base_url),
        *(("CORS_ORIGINS", origin) for origin in cors_origins),
    ):
        if urlsplit(url).scheme.lower() != "https":
            return f"{name} must use https in production ({url!r})."
    api_host = (urlsplit(api_base_url).hostname or "").lower()
    if api_host not in {host.lower() for host in allowed_hosts}:
        return f"ALLOWED_HOSTS must include the API's host {api_host!r} (from API_BASE_URL)."
    if _origin(frontend_url) == _origin(api_base_url):
        return None  # one domain: no cross-origin requests at all
    if _origin(frontend_url) not in {_origin(origin) for origin in cors_origins}:
        return (
            f"The site ({_origin(frontend_url)}) and API ({_origin(api_base_url)}) are on different hosts, "
            "so CORS_ORIGINS must include the site's origin."
        )
    site = (urlsplit(frontend_url).hostname or "").lower().removeprefix("www.")
    if api_host != site and not api_host.endswith(f".{site}"):
        return (
            f"The API host {api_host!r} must be {site!r} or a subdomain of it (e.g. api.{site}); otherwise browsers "
            "treat it as another site and won't send the session cookie."
        )
    return None


CommaList = Annotated[list[str], NoDecode]
"""A list read from a comma-separated env var (``A,B,C``) instead of JSON."""


class Environment(StrEnum):
    DEVELOPMENT = "development"
    STAGING = "staging"
    PRODUCTION = "production"


class DbSslMode(StrEnum):
    DISABLE = "disable"
    VERIFY_FULL = "verify-full"


class TokenCipherKind(StrEnum):
    LOCAL = "local"
    KMS = "kms"


def _split_csv(value: object) -> object:
    if isinstance(value, str):
        return [item.strip() for item in value.split(",") if item.strip()]
    return value


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # --- App -----------------------------------------------------------------------------------------------
    env: Environment = Environment.DEVELOPMENT
    app_name: str = "peachclub-api"
    secret_key: SecretStr
    frontend_url: str = "http://localhost:5173"
    api_base_url: str = "http://localhost:8000"
    cors_origins: CommaList = Field(default_factory=list)
    allowed_hosts: CommaList = Field(default_factory=lambda: ["localhost", "127.0.0.1"])
    # Proxies allowed to set X-Forwarded-For/-Proto (IPs or CIDRs, e.g. the load balancer's subnet). Client IPs
    # for rate limiting come from here, so a wildcard would let anyone spoof their IP.
    forwarded_allow_ips: CommaList = Field(default_factory=lambda: ["127.0.0.1"])
    log_level: str = "INFO"

    # --- Database ----------------------------------------------------------------------------------------------
    # Exactly one source per role: a URL (local dev) or an AWS Secrets Manager ARN (spec section 8.2).
    database_url: SecretStr | None = None
    migration_database_url: SecretStr | None = None
    db_secret_arn: str | None = None
    migration_db_secret_arn: str | None = None
    db_ssl_mode: DbSslMode = DbSslMode.DISABLE
    db_ssl_root_cert: str | None = None
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=10, ge=0)
    # Under load, waiting long for a pooled connection only piles requests up. Fail fast with a 503 instead.
    db_pool_timeout_seconds: float = Field(default=5.0, gt=0)
    db_connect_timeout_seconds: float = Field(default=5.0, gt=0)
    # Client-side backstop per query. The server-side statement_timeout is set on the role (scripts/db_roles.sql).
    db_command_timeout_seconds: float = Field(default=10.0, gt=0)
    db_statement_cache_size: int = Field(default=100, ge=0)  # set 0 behind RDS Proxy / pgbouncer (decision D3)
    # How long credentials read from Secrets Manager are reused before re-reading (picks up rotated passwords).
    db_secret_cache_seconds: int = Field(default=300, ge=0)
    aws_region: str = "ap-south-1"

    # --- Redis: sessions and rate limits (M3) ----------------------------------------------------------------
    # Optional in development (no sessions, in-memory rate limits); required in staging and production.
    redis_url: SecretStr | None = None
    # Per-process cap, so autoscaling can't exhaust Redis's client limit. When full, calls fail fast (handled).
    redis_max_connections: int = Field(default=50, ge=1)

    # --- Token encryption (M3) -------------------------------------------------------------------------------
    token_cipher: TokenCipherKind = TokenCipherKind.LOCAL
    token_enc_keys: SecretStr | None = None
    token_enc_active_key_id: str | None = None
    kms_key_id: str | None = None
    token_data_keys_encrypted: SecretStr | None = None

    # --- Instagram (Meta's Unified login) --------------------------------------------------------------------
    ig_app_id: str | None = None  # the *Meta* app's id and secret (App settings > Basic), not "Instagram app ID"
    ig_app_secret: SecretStr | None = None
    ig_config_id: str | None = None  # which permissions and accounts Meta asks the creator for; not a secret
    ig_redirect_uri: str | None = None
    ig_graph_version: str = Field(default="v27.0", pattern=r"^v\d+\.\d+$")  # part of every Instagram URL

    # --- YouTube ---------------------------------------------------------------------------------------------
    google_client_id: str | None = None
    google_client_secret: SecretStr | None = None
    google_redirect_uri: str | None = None
    # Our share of Google's 10,000 units a day; the rest is for sign-ins and retries. One sync costs 3.
    yt_daily_units: int = Field(default=9000, ge=0)
    # Turn on only after the owner accepted YouTube's "Analytics & Reporting" terms: then we may calculate our own
    # numbers (engagement rates, averages) and keep them longer than 30 days (docs/M6-DESIGN.md section 6).
    yt_reporting_terms_accepted: bool = False

    # --- Product rules (config, so they change without a migration) -----------------------------------------
    reserved_handles: CommaList = Field(default_factory=lambda: DEFAULT_RESERVED_HANDLES.split(","))
    lanes: CommaList = Field(default_factory=lambda: DEFAULT_LANES.split(","))
    min_ig_followers: int = Field(default=1000, ge=0)  # D1
    min_yt_subscribers: int = Field(default=2000, ge=0)  # D1
    terms_version: str = "2026-12-24"  # the "Last updated" date of terms.html; stored with each sign-up

    # --- Kill-switch defaults (F3). M2 moves the live values to the feature_flags table. ---------------------
    flag_signups_enabled: bool = True
    flag_instagram_enabled: bool = True
    flag_youtube_enabled: bool = True
    flag_sync_enabled: bool = True

    @field_validator("cors_origins", "allowed_hosts", "forwarded_allow_ips", "reserved_handles", "lanes", mode="before")
    @classmethod
    def _split_lists(cls, value: object) -> object:
        return _split_csv(value)

    @field_validator("reserved_handles", "lanes")
    @classmethod
    def _lowercase(cls, value: list[str]) -> list[str]:
        return [item.lower() for item in value]

    @field_validator("frontend_url", "api_base_url")
    @classmethod
    def _strip_trailing_slash(cls, value: str) -> str:
        return value.rstrip("/")

    @field_validator("secret_key")
    @classmethod
    def _secret_key_strength(cls, value: SecretStr) -> SecretStr:
        raw = value.get_secret_value()
        try:
            decoded = base64.b64decode(raw, validate=True)
        except (binascii.Error, ValueError):
            decoded = raw.encode()
        if len(decoded) < 32:
            raise ValueError("SECRET_KEY must be at least 32 random bytes (base64-encoded).")
        return value

    @field_validator("cors_origins")
    @classmethod
    def _no_wildcard_origin(cls, value: list[str]) -> list[str]:
        if "*" in value:
            raise ValueError("CORS_ORIGINS must be an explicit allow-list; '*' is not allowed.")
        return [origin.rstrip("/") for origin in value]

    @field_validator("database_url", "migration_database_url")
    @classmethod
    def _postgres_url(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None and not value.get_secret_value().startswith(("postgresql://", "postgresql+asyncpg://")):
            raise ValueError("Database URLs must start with postgresql:// or postgresql+asyncpg://.")
        return value

    @model_validator(mode="after")
    def _check_combinations(self) -> Self:
        if self.database_url is not None and self.db_secret_arn:
            raise ValueError("Set exactly one of DATABASE_URL or DB_SECRET_ARN, not both.")
        if self.migration_database_url is not None and self.migration_db_secret_arn:
            raise ValueError("Set exactly one of MIGRATION_DATABASE_URL or MIGRATION_DB_SECRET_ARN, not both.")
        if not self.is_development:
            # Development may run without a database or Redis (e.g. unit tests); a deployed environment never may.
            if not self.database_configured:
                raise ValueError(f"{self.env.value} needs DB_SECRET_ARN (or DATABASE_URL).")
            if self.redis_url is None:
                raise ValueError(f"{self.env.value} needs REDIS_URL.")
        if self.is_production:
            self._validate_production()
        if self.db_ssl_mode is DbSslMode.VERIFY_FULL and not self.db_ssl_root_cert:
            raise ValueError("DB_SSL_MODE=verify-full needs DB_SSL_ROOT_CERT (path to the RDS CA bundle).")
        return self

    def _validate_production(self) -> None:
        if self.token_cipher is TokenCipherKind.LOCAL:
            raise ValueError("TOKEN_CIPHER=local is not allowed in production; use kms.")
        if self.token_data_keys_encrypted is None or not self.token_enc_active_key_id:
            raise ValueError("TOKEN_CIPHER=kms needs TOKEN_DATA_KEYS_ENCRYPTED and TOKEN_ENC_ACTIVE_KEY_ID.")
        for name in ("frontend_url", "api_base_url"):
            # CSRF origin checks and OAuth redirects are built from these; a localhost default would break both.
            host = (urlsplit(getattr(self, name)).hostname or "").lower()
            if name not in self.model_fields_set or not host or host in _LOCAL_HOSTS:
                raise ValueError(f"Production needs an explicit, non-local {name.upper()}.")
        problem = frontend_api_layout_problem(
            self.frontend_url, self.api_base_url, self.cors_origins, self.allowed_hosts
        )
        if problem:
            raise ValueError(problem)
        self._validate_production_platforms()
        if self.db_ssl_mode is not DbSslMode.VERIFY_FULL:
            raise ValueError("Production requires DB_SSL_MODE=verify-full.")
        local_only = set(self.allowed_hosts) <= _LOCAL_HOSTS
        if "allowed_hosts" not in self.model_fields_set or local_only or "*" in self.allowed_hosts:
            raise ValueError("Production needs an explicit ALLOWED_HOSTS with the public domain(s), no '*'.")
        if "forwarded_allow_ips" not in self.model_fields_set or not self.forwarded_allow_ips:
            raise ValueError("Production needs an explicit FORWARDED_ALLOW_IPS (load balancer IPs/CIDRs), no '*'.")
        for entry in self.forwarded_allow_ips:
            try:
                ipaddress.ip_network(entry, strict=False)
            except ValueError:
                raise ValueError(
                    f"FORWARDED_ALLOW_IPS entry {entry!r} is not an IP address or CIDR (and '*' is not allowed)."
                ) from None

    def _validate_production_platforms(self) -> None:
        for platform, missing in self.partly_configured_platforms().items():
            raise ValueError(
                f"{platform} is only partly configured: set {', '.join(missing)}, or clear its other settings."
            )
        for name in ("ig_redirect_uri", "google_redirect_uri"):
            uri = getattr(self, name)
            if uri and not (urlsplit(uri).scheme.lower() == "https" and urlsplit(uri).hostname):
                raise ValueError(f"{name.upper()} must be a full https address in production.")

    # --- Derived values ----------------------------------------------------------------------------------
    @property
    def is_production(self) -> bool:
        return self.env is Environment.PRODUCTION

    @property
    def is_development(self) -> bool:
        return self.env is Environment.DEVELOPMENT

    @property
    def database_configured(self) -> bool:
        return self.database_url is not None or bool(self.db_secret_arn)

    @property
    def token_cipher_configured(self) -> bool:
        """Whether token encryption is set up. Production always is (validated above)."""
        if self.token_cipher is TokenCipherKind.KMS:
            return True
        return self.token_enc_keys is not None or bool(self.token_enc_active_key_id)

    def partly_configured_platforms(self) -> dict[str, list[str]]:
        """Platform -> the settings still missing, for platforms with some but not all of them."""
        problems: dict[str, list[str]] = {}
        for platform, names in _PLATFORM_SETTINGS.items():
            missing = [name.upper() for name in names if not getattr(self, name)]
            if 0 < len(missing) < len(names):
                problems[platform] = missing
        return problems

    @property
    def instagram_configured(self) -> bool:
        return bool(self.ig_app_id and self.ig_app_secret and self.ig_config_id and self.ig_redirect_uri)

    @property
    def youtube_configured(self) -> bool:
        return bool(self.google_client_id and self.google_client_secret and self.google_redirect_uri)


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Load settings once per process. Tests pass their own ``Settings`` to ``create_app`` instead."""
    return Settings()  # required fields (SECRET_KEY) come from the environment
