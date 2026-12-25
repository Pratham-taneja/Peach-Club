"""Shared fixtures. Settings are built explicitly (no .env file) so tests never depend on a developer's machine."""

from __future__ import annotations

import base64
import sys
from collections.abc import AsyncIterator, Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient
from redis.asyncio import Redis

from app.core.config import Settings
from app.core.crypto import LocalKeyCipher
from app.main import create_app
from tests.db import DatabaseUrls, test_database  # noqa: F401 - real-Postgres fixture (tests/db.py), shared by all tests
from tests.redis_support import clean_redis  # noqa: F401 - real-Redis fixture (tests/redis_support.py)
from tests.site_support import World, open_world, world_settings
from tests.social_support import Store, open_store

TEST_SECRET = base64.b64encode(b"x" * 32).decode()
# A throwaway self-signed CA certificate (its private key was discarded), so verify-full settings can build a real
# SSL context in tests. It is not trusted by anything.
TEST_CA_BUNDLE = str(Path(__file__).parent / "fixtures" / "test-ca.pem")


def make_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "_env_file": None,
        "secret_key": TEST_SECRET,
        "allowed_hosts": "testserver,localhost",
        "cors_origins": "http://localhost:5173",
    }
    values.update(overrides)
    return Settings(**values)


def production_settings(**overrides: Any) -> Settings:
    values: dict[str, Any] = {
        "env": "production",
        "cors_origins": "",
        "db_secret_arn": "arn:aws:secretsmanager:ap-south-1:000000000000:secret:test",
        "token_cipher": "kms",
        "db_ssl_mode": "verify-full",
        "db_ssl_root_cert": TEST_CA_BUNDLE,
        "allowed_hosts": "peach.club,testserver",
        "forwarded_allow_ips": "10.0.0.0/16",
        "frontend_url": "https://peach.club",
        "api_base_url": "https://peach.club",
        "redis_url": "rediss://redis.internal:6379/0",
        "token_data_keys_encrypted": '{"k1": "ZmFrZS1rbXMtYmxvYg=="}',  # fake KMS blob; tests never call KMS
        "token_enc_active_key_id": "k1",
    }
    values.update(overrides)
    return make_settings(**values)


class _NoAws:
    """Stands in for boto3 in every test: any AWS client (Secrets Manager, KMS) fails instead of calling AWS."""

    @staticmethod
    def client(service: str, **_: object) -> object:
        raise ConnectionError(f"AWS calls are disabled in tests ({service})")


@pytest.fixture(autouse=True)
def _no_aws_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never talk to AWS, even on a machine with AWS credentials. Production settings use fake ARNs and
    key blobs; code that would use them gets an error here. Tests that need a fake AWS service patch it again."""
    monkeypatch.setitem(sys.modules, "boto3", _NoAws)


@pytest.fixture
def production_app_without_aws(monkeypatch: pytest.MonkeyPatch) -> None:
    """Let a production-settings app start in tests: a local test key instead of unwrapping data keys with KMS."""

    async def local_cipher(_: Settings) -> LocalKeyCipher:
        return LocalKeyCipher({"k1": b"t" * 32}, "k1")

    monkeypatch.setattr("app.main.build_token_cipher", local_cipher)


@pytest.fixture
def settings_factory() -> Callable[..., Settings]:
    return make_settings


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app(make_settings())) as test_client:
        yield test_client


@pytest.fixture
async def store(test_database: DatabaseUrls) -> AsyncIterator[Store]:  # noqa: F811 - the fixture imported above
    """Social accounts straight in the database, for the sync, stats and deletion tests."""
    async with open_store(test_database.app, make_settings()) as opened:
        yield opened


@pytest.fixture
def world(test_database: DatabaseUrls, clean_redis: tuple[str, Redis]) -> Iterator[World]:  # noqa: F811
    """One browser on our site, with fake platforms (tests/site_support.py)."""
    dsn = DatabaseUrls.asyncpg_dsn(test_database.app)
    with open_world(make_settings(**world_settings(dsn, clean_redis[0])), dsn, clean_redis[0]) as opened:
        yield opened
