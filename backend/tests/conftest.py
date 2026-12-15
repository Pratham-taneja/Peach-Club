"""Shared fixtures. Settings are built explicitly (no .env file) so tests never depend on a developer's machine."""

from __future__ import annotations

import base64
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.db.credentials import DbCredentials, SecretsManagerCredentials
from app.main import create_app
from tests.db import test_database  # noqa: F401 - real-Postgres fixture (tests/db.py), shared by all tests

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
    }
    values.update(overrides)
    return make_settings(**values)


@pytest.fixture(autouse=True)
def _no_aws_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tests never talk to AWS, even on a machine with AWS credentials. Production settings use a fake secret ARN;
    any code path that would read it fails here instead of calling Secrets Manager."""

    def refuse(_: SecretsManagerCredentials) -> DbCredentials:
        raise ConnectionError("AWS calls are disabled in tests")

    monkeypatch.setattr(SecretsManagerCredentials, "_fetch", refuse)


@pytest.fixture
def settings_factory() -> Callable[..., Settings]:
    return make_settings


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app(make_settings())) as test_client:
        yield test_client
