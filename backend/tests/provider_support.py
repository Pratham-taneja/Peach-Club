"""Shared helpers for provider tests. All platform responses are fake (tests/fixtures); nothing calls the internet."""

from __future__ import annotations

import json
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

NOW = datetime(2026, 12, 23, 12, tzinfo=UTC)
FIXTURES = Path(__file__).parent / "fixtures"


def fixture(name: str) -> Any:
    """A fresh copy, so a test may change it."""
    return json.loads((FIXTURES / f"{name}.json").read_text())


async def no_sleep(_: float) -> None:
    return None
