from __future__ import annotations

import base64
from typing import Any

import pytest
from pydantic import ValidationError

from app.core.config import Settings
from tests.conftest import make_settings, production_settings


def test_comma_separated_lists_are_parsed_and_normalised() -> None:
    settings = make_settings(
        cors_origins="http://localhost:5173/, http://localhost:4173",
        lanes="Beauty, FOOD",
        frontend_url="http://localhost:5173/",
    )
    assert settings.cors_origins == ["http://localhost:5173", "http://localhost:4173"]
    assert settings.lanes == ["beauty", "food"]
    assert settings.frontend_url == "http://localhost:5173"


def test_defaults_include_spec_reserved_handles_and_lanes() -> None:
    settings = make_settings()
    assert {"admin", "api", "me", "privacy", "peach"} <= set(settings.reserved_handles)
    assert settings.lanes == ["beauty", "fashion", "lifestyle", "food", "tech", "fitness", "comedy", "travel"]


@pytest.mark.parametrize("secret", ["short", base64.b64encode(b"x" * 16).decode()])
def test_weak_secret_key_is_rejected(secret: str) -> None:
    with pytest.raises(ValidationError, match="SECRET_KEY"):
        make_settings(secret_key=secret)


def test_wildcard_cors_is_rejected() -> None:
    with pytest.raises(ValidationError, match="explicit allow-list"):
        make_settings(cors_origins="*")


def test_database_url_and_secret_arn_are_mutually_exclusive() -> None:
    with pytest.raises(ValidationError, match="exactly one"):
        make_settings(database_url="postgresql+asyncpg://u:p@h/db", db_secret_arn="arn:x")


def test_production_refuses_local_token_cipher() -> None:
    with pytest.raises(ValidationError, match="TOKEN_CIPHER=local"):
        production_settings(token_cipher="local")


def test_production_requires_verified_tls_to_the_database() -> None:
    with pytest.raises(ValidationError, match="verify-full"):
        production_settings(db_ssl_mode="disable", db_ssl_root_cert=None)


def test_verify_full_needs_a_ca_bundle() -> None:
    with pytest.raises(ValidationError, match="DB_SSL_ROOT_CERT"):
        make_settings(db_ssl_mode="verify-full")


def test_production_needs_a_database_source() -> None:
    with pytest.raises(ValidationError, match="DB_SECRET_ARN"):
        production_settings(db_secret_arn=None)


def test_valid_production_settings_load() -> None:
    settings = production_settings()
    assert settings.is_production
    assert not settings.instagram_configured


def test_production_rejects_default_local_hosts() -> None:
    with pytest.raises(ValidationError, match="ALLOWED_HOSTS"):
        production_settings(allowed_hosts="localhost,127.0.0.1")


def _production_without(field: str) -> dict[str, Any]:
    """Valid production values with one field left unset (so its default applies)."""
    values: dict[str, Any] = {
        "_env_file": None,
        "secret_key": base64.b64encode(b"x" * 32).decode(),
        "env": "production",
        "db_secret_arn": "arn:x",
        "token_cipher": "kms",
        "db_ssl_mode": "verify-full",
        "db_ssl_root_cert": "/c.pem",
        "allowed_hosts": "peach.club",
        "forwarded_allow_ips": "10.0.0.0/16",
    }
    del values[field]
    return values


def test_production_requires_allowed_hosts_to_be_set_explicitly() -> None:
    with pytest.raises(ValidationError, match="ALLOWED_HOSTS"):
        Settings(**_production_without("allowed_hosts"))


def test_production_requires_proxy_trust_to_be_set_explicitly() -> None:
    with pytest.raises(ValidationError, match="FORWARDED_ALLOW_IPS"):
        Settings(**_production_without("forwarded_allow_ips"))


def test_production_rejects_wildcard_proxy_trust() -> None:
    with pytest.raises(ValidationError, match="FORWARDED_ALLOW_IPS"):
        production_settings(forwarded_allow_ips="*")


@pytest.mark.parametrize("proxies", ["", "   ", "load-balancer", "10.0.0.0/16,not-an-ip", "10.0.0.0/99"])
def test_production_rejects_empty_or_malformed_proxy_trust(proxies: str) -> None:
    with pytest.raises(ValidationError, match="FORWARDED_ALLOW_IPS"):
        production_settings(forwarded_allow_ips=proxies)


def test_production_accepts_ip_and_cidr_proxy_trust() -> None:
    assert production_settings(forwarded_allow_ips="10.0.0.0/16, 10.1.2.3").forwarded_allow_ips == [
        "10.0.0.0/16",
        "10.1.2.3",
    ]


def test_deployed_environments_need_a_database() -> None:
    with pytest.raises(ValidationError, match="staging needs DB_SECRET_ARN"):
        make_settings(env="staging")
    assert make_settings(env="staging", database_url="postgresql+asyncpg://u:p@h/db").database_configured


def test_development_may_run_without_a_database() -> None:
    assert not make_settings().database_configured


def test_migration_url_and_secret_arn_are_mutually_exclusive() -> None:
    with pytest.raises(ValidationError, match="MIGRATION_DATABASE_URL or MIGRATION_DB_SECRET_ARN"):
        make_settings(migration_database_url="postgresql://u:p@h/db", migration_db_secret_arn="arn:x")


def test_database_url_must_be_postgres() -> None:
    with pytest.raises(ValidationError, match="postgresql"):
        make_settings(database_url="mysql://u:p@h/db")
