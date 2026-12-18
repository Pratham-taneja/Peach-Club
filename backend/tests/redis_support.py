"""Real-Redis test fixture (spec section 2: tests run against real Redis).

Set ``TEST_REDIS_URL`` to a **local or CI** Redis, using a database number nothing else uses, for example:

    TEST_REDIS_URL=redis://localhost:6379/15 uv run pytest

Each test that uses it starts and ends with that database flushed, so the fixture refuses non-local hosts.
Without the variable, Redis tests are skipped.
"""

from __future__ import annotations

import os
from collections.abc import AsyncIterator
from urllib.parse import urlsplit

import pytest
from redis.asyncio import Redis

from app.core.redis import create_redis_client

_SAFE_HOSTS = {"localhost", "127.0.0.1", "::1", "redis"}


def redis_url_or_skip() -> str:
    raw = os.environ.get("TEST_REDIS_URL")
    if not raw:
        pytest.skip("TEST_REDIS_URL is not set (see tests/redis_support.py)")
    host = urlsplit(raw).hostname
    if host not in _SAFE_HOSTS:
        pytest.fail(f"Refusing to flush Redis on non-local host {host!r}.")
    return raw


@pytest.fixture
async def clean_redis() -> AsyncIterator[tuple[str, Redis]]:
    url = redis_url_or_skip()
    client = create_redis_client(url)
    await client.flushdb()
    try:
        yield url, client
    finally:
        await client.flushdb()
        await client.aclose()
