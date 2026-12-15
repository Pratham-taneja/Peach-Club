"""Shared fixtures. Settings are built explicitly (no .env file) so tests never depend on a developer's machine."""

from __future__ import annotations

import base64
from collections.abc import Callable, Iterator
from typing import Any

import pytest
from fastapi.testclient import TestClient

from app.core.config import Settings
from app.main import create_app

TEST_SECRET = base64.b64encode(b"x" * 32).decode()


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
        "db_ssl_root_cert": "/app/certs/rds-global-bundle.pem",
        "allowed_hosts": "peach.club,testserver",
        "forwarded_allow_ips": "10.0.0.0/16",
    }
    values.update(overrides)
    return make_settings(**values)


@pytest.fixture
def settings_factory() -> Callable[..., Settings]:
    return make_settings


@pytest.fixture
def client() -> Iterator[TestClient]:
    with TestClient(create_app(make_settings())) as test_client:
        yield test_client
