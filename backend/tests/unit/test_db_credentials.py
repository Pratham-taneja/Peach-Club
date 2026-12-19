"""Credential sources and the connect path: secret parsing, caching, rotation retry, failure mapping."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace
from typing import Any

import asyncpg
import pytest
from pydantic import SecretStr

from app.core.config import DbSslMode
from app.core.errors import DependencyUnavailableError
from app.db import credentials as credentials_module
from app.db import session as session_module
from app.db.credentials import (
    DatabaseConfigError,
    DbCredentials,
    SecretsManagerCredentials,
    UrlCredentials,
    parse_secret,
)
from app.db.session import Database, build_ssl_context
from tests.conftest import make_settings

SECRET = {"username": "peachclub_app", "password": "s3cret-pw", "host": "db.internal", "port": 5432, "dbname": "pc"}


def test_parse_secret() -> None:
    credentials = parse_secret(json.dumps(SECRET))
    assert (credentials.user, credentials.host, credentials.port, credentials.database) == (
        "peachclub_app",
        "db.internal",
        5432,
        "pc",
    )
    assert credentials.password.get_secret_value() == "s3cret-pw"
    assert "s3cret-pw" not in repr(credentials)


@pytest.mark.parametrize(
    ("secret", "message"),
    [
        ("not json s3cret-pw", "not valid JSON"),
        ("[]", "JSON object"),
        (json.dumps({**SECRET, "password": ""}), "missing: password"),
        (json.dumps({**SECRET, "port": "abc"}), "invalid port"),
    ],
)
def test_parse_secret_errors_never_include_values(secret: str, message: str) -> None:
    with pytest.raises(DatabaseConfigError, match=message) as excinfo:
        parse_secret(secret)
    assert "s3cret-pw" not in str(excinfo.value)


async def test_url_credentials() -> None:
    credentials = await UrlCredentials(SecretStr("postgresql+asyncpg://app:pw@localhost:5433/peachclub")).get()
    assert credentials.connect_kwargs() == {
        "user": "app",
        "password": "pw",
        "host": "localhost",
        "port": 5433,
        "database": "peachclub",
    }


def test_url_credentials_need_user_host_and_database() -> None:
    with pytest.raises(DatabaseConfigError):
        UrlCredentials(SecretStr("postgresql://localhost"))


class FakeSecrets(SecretsManagerCredentials):
    def __init__(self, cache_seconds: int = 300) -> None:
        super().__init__("arn:aws:secretsmanager:ap-south-1:0:secret:x", "ap-south-1", cache_seconds)
        self.calls = 0
        self.fail = False
        self.password = "first"

    def _fetch(self) -> DbCredentials:
        self.calls += 1
        if self.fail:
            raise ConnectionError("secrets manager unreachable")
        return parse_secret(json.dumps({**SECRET, "password": self.password}))


async def test_secret_is_cached_and_fetched_once_under_concurrency() -> None:
    source = FakeSecrets()
    results = await asyncio.gather(*(source.get() for _ in range(20)))
    assert source.calls == 1
    assert {r.password.get_secret_value() for r in results} == {"first"}


async def test_invalidate_rereads_the_rotated_secret() -> None:
    source = FakeSecrets()
    await source.get()
    source.password = "rotated"
    assert (await source.get()).password.get_secret_value() == "first"  # still cached
    source.invalidate()
    assert (await source.get()).password.get_secret_value() == "rotated"


async def test_invalidate_works_on_a_freshly_booted_host(monkeypatch: pytest.MonkeyPatch) -> None:
    # time.monotonic() counts from boot on Linux; a new container or CI runner can be up for less than the cache
    # lifetime. Invalidation must not depend on uptime (this failed only in CI before the fix).
    monkeypatch.setattr(credentials_module, "time", SimpleNamespace(monotonic=lambda: 12.0))
    source = FakeSecrets()
    await source.get()
    source.password = "rotated"
    source.invalidate()
    assert (await source.get()).password.get_secret_value() == "rotated"


async def test_secrets_manager_outage_keeps_the_cached_credentials() -> None:
    source = FakeSecrets(cache_seconds=0)
    await source.get()
    source.fail = True
    assert (await source.get()).password.get_secret_value() == "first"


async def test_secrets_manager_outage_with_nothing_cached_raises() -> None:
    source = FakeSecrets()
    source.fail = True
    with pytest.raises(ConnectionError):
        await source.get()


async def test_connect_retries_once_with_rotated_password(monkeypatch: pytest.MonkeyPatch) -> None:
    source = FakeSecrets()
    seen: list[str] = []

    async def fake_connect(**kwargs: Any) -> str:
        seen.append(kwargs["password"])
        if kwargs["password"] == "first":
            source.password = "rotated"  # the secret was rotated just before this connect
            raise asyncpg.InvalidPasswordError("password authentication failed")
        return "connection"

    monkeypatch.setattr(session_module.asyncpg, "connect", fake_connect)
    database = Database(source, make_settings())
    assert await database._connect() == "connection"
    assert seen == ["first", "rotated"]


async def test_connect_does_not_loop_when_the_password_is_simply_wrong(monkeypatch: pytest.MonkeyPatch) -> None:
    async def fake_connect(**_: Any) -> str:
        raise asyncpg.InvalidPasswordError("password authentication failed")

    monkeypatch.setattr(session_module.asyncpg, "connect", fake_connect)
    database = Database(FakeSecrets(), make_settings())
    with pytest.raises(asyncpg.InvalidPasswordError):
        await database._connect()


@pytest.mark.parametrize("error", [ConnectionRefusedError(61, "refused"), TimeoutError()])
async def test_network_failures_become_dependency_unavailable(
    monkeypatch: pytest.MonkeyPatch, error: Exception
) -> None:
    async def fake_connect(**_: Any) -> str:
        raise error

    monkeypatch.setattr(session_module.asyncpg, "connect", fake_connect)
    database = Database(FakeSecrets(), make_settings())
    with pytest.raises(DependencyUnavailableError):
        await database._connect()


async def test_pooler_mode_disables_statement_caching() -> None:
    database = Database(FakeSecrets(), make_settings(db_statement_cache_size=0))
    assert database._connect_kwargs["statement_cache_size"] == 0
    assert database._adapter_kwargs["prepared_statement_cache_size"] == 0
    name_func = database._adapter_kwargs["prepared_statement_name_func"]
    assert name_func() != name_func()  # unique names per statement
    await database.dispose()


def test_ssl_disabled_in_development() -> None:
    assert build_ssl_context(make_settings()) is False


def test_ssl_verify_full_with_a_missing_ca_bundle_fails_clearly() -> None:
    settings = make_settings(db_ssl_mode=DbSslMode.VERIFY_FULL, db_ssl_root_cert="/nonexistent/rds-bundle.pem")
    with pytest.raises(DatabaseConfigError, match="DB_SSL_ROOT_CERT"):
        build_ssl_context(settings)
