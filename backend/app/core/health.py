"""Readiness checks (``GET /api/v1/health/ready``).

Each dependency registers one async check at startup: the database in M2 (plus the schema-version gate from plan
F6), Redis in M3. A check returns normally when healthy and raises otherwise. Checks run concurrently with a short
timeout, so a hung dependency makes the instance "not ready" quickly instead of hanging the load balancer probe.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable

ReadinessCheck = Callable[[], Awaitable[None]]
CHECK_TIMEOUT_SECONDS = 2.0


class ReadinessRegistry:
    def __init__(self) -> None:
        self._checks: dict[str, ReadinessCheck] = {}

    def register(self, name: str, check: ReadinessCheck) -> None:
        self._checks[name] = check

    async def run(self) -> dict[str, bool]:
        names = list(self._checks)
        results = await asyncio.gather(
            *(asyncio.wait_for(self._checks[name](), CHECK_TIMEOUT_SECONDS) for name in names),
            return_exceptions=True,
        )
        return {name: not isinstance(result, BaseException) for name, result in zip(names, results, strict=True)}
