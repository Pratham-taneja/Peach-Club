"""The one way providers call a platform: timeouts, retries, circuit breaker and safe errors (spec section 10).

- 2 retries with backoff on 5xx and 429 only. Requests that can't be repeated (OAuth codes) pass ``retry=False``.
- Every failure becomes a :class:`ProviderError`. It and the log line hold short codes only: URLs,
  bodies and httpx exceptions can carry tokens or creator data, so they never leave this module.
- Only failures of the platform itself count towards the breaker. One creator's expired token never does.
"""

from __future__ import annotations

import asyncio
import math
import random
import re
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from typing import Any, Literal

import httpx
import structlog

from app.core.circuit_breaker import CircuitBreakers, CircuitOpenError, Outcome
from app.modules.social.providers.base import ErrorKind, Platform, ProviderError

log = structlog.get_logger(__name__)

ATTEMPT_TIMEOUT_SECONDS = 15.0
MAX_RETRIES = 2
MAX_WAIT_SECONDS = 5.0  # a longer Retry-After is reported to the caller instead of holding a worker
_OUTAGE_KINDS = frozenset({ErrorKind.UNAVAILABLE, ErrorKind.QUOTA_EXHAUSTED})
_SAFE_REASON = re.compile(r"[A-Za-z0-9_.-]{1,64}")

Classifier = Callable[[int, Mapping[str, Any]], tuple[ErrorKind, str | None]]
"""Maps (HTTP status, JSON body) of a failed response to what it means, plus the platform's own short code."""


def classify_status(status: int, _body: Mapping[str, Any]) -> tuple[ErrorKind, str | None]:
    """What an HTTP status means when the body says nothing more specific."""
    if status == httpx.codes.UNAUTHORIZED:
        return ErrorKind.AUTH, None
    if status == httpx.codes.TOO_MANY_REQUESTS:
        return ErrorKind.RATE_LIMITED, None
    if status >= httpx.codes.INTERNAL_SERVER_ERROR:
        return ErrorKind.UNAVAILABLE, None
    return ErrorKind.REJECTED, None


@dataclass(frozen=True, slots=True)
class Service:
    """One platform API. Services with separate ``name``s have separate circuit breakers."""

    platform: Platform
    name: str
    classify: Classifier
    any_answer: bool = False  # a success may come without JSON


def create_http_client() -> httpx.AsyncClient:
    """A connection pool. Each platform gets its own, so one that hangs can't use up the other's connections."""
    return httpx.AsyncClient(
        timeout=httpx.Timeout(ATTEMPT_TIMEOUT_SECONDS, connect=5.0, pool=5.0),
        limits=httpx.Limits(max_connections=50, max_keepalive_connections=20),
        headers={"Accept": "application/json"},
        follow_redirects=False,  # a redirect could carry a token to another host
    )


class ProviderHttp:
    def __init__(
        self,
        client: httpx.AsyncClient,
        breakers: CircuitBreakers,
        *,
        attempt_timeout_seconds: float = ATTEMPT_TIMEOUT_SECONDS,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ) -> None:
        self._client = client
        self._breakers = breakers
        self._attempt_timeout = attempt_timeout_seconds
        self._sleep = sleep

    async def request(
        self,
        service: Service,
        method: Literal["GET", "POST"],
        url: str,
        *,
        params: Mapping[str, str] | None = None,
        form: Mapping[str, str] | None = None,
        token: str | None = None,
        retry: bool = True,
    ) -> dict[str, Any]:
        """The JSON object the platform returned, or :class:`ProviderError`."""
        request = self._client.build_request(
            method, url, params=params, data=form, headers={"Authorization": f"Bearer {token}"} if token else None
        )
        try:
            permit = await self._breakers.acquire(service.name)
        except CircuitOpenError as exc:
            raise ProviderError(
                service.platform, ErrorKind.UNAVAILABLE, reason="circuit_open", retry_after=exc.retry_after
            ) from None
        outcome = Outcome.ABANDONED  # stays so if we're cancelled, or on a bug of ours
        try:
            body = await self._attempts(service, request, MAX_RETRIES if retry else 0)
            outcome = Outcome.SUCCESS
        except ProviderError as error:
            if error.reason != "pool_timeout":  # our own congestion says nothing about the platform
                outcome = Outcome.FAILURE if error.kind in _OUTAGE_KINDS else Outcome.SUCCESS
            emit = log.error if error.kind is ErrorKind.MISCONFIGURED else log.warning  # the first is ours to fix
            emit(
                "provider_call_failed",
                service=service.name,
                kind=error.kind.value,
                status_code=error.status_code,
                reason=error.reason,
            )
            raise
        finally:
            await self._breakers.report(permit, outcome)
        return body

    async def _attempts(self, service: Service, request: httpx.Request, retries: int) -> dict[str, Any]:
        failure: ProviderError | None = None  # of the previous attempt
        for attempt in range(retries + 1):
            try:
                response = await self._send(service, request)
            except ProviderError as error:
                if failure is not None and error.reason == "pool_timeout":
                    raise failure from None  # our congestion must not hide that the platform itself just failed
                raise
            if response.is_success:
                body = _json_object(response)
                if body is None and service.any_answer:
                    return {}
                if body is None:
                    raise ProviderError(
                        service.platform,
                        ErrorKind.UNAVAILABLE,
                        status_code=response.status_code,
                        reason="not_json",
                    )
                return body
            kind, reason = service.classify(response.status_code, _json_object(response) or {})
            retry_after = _retry_after(response)
            repeatable = response.is_server_error or response.status_code == httpx.codes.TOO_MANY_REQUESTS
            worth_it = (
                kind in {ErrorKind.UNAVAILABLE, ErrorKind.RATE_LIMITED} and (retry_after or 0) <= MAX_WAIT_SECONDS
            )
            failure = ProviderError(
                service.platform,
                kind,
                status_code=response.status_code,
                reason=reason if reason and _SAFE_REASON.fullmatch(reason) else None,
                retry_after=retry_after,
            )
            if attempt == retries or not repeatable or not worth_it:
                raise failure
            # Jitter keeps many workers from retrying in step, also when all were told to wait equally long.
            backoff = 2**attempt * random.uniform(0.5, 0.9)  # noqa: S311 - not security related
            await self._sleep((retry_after or 0) + backoff)
        raise AssertionError("unreachable: the last attempt returns or raises")

    async def _send(self, service: Service, request: httpx.Request) -> httpx.Response:
        # httpx's timeouts are per read, so a slow drip of bytes could last forever: cap the whole attempt too.
        try:
            async with asyncio.timeout(self._attempt_timeout):
                return await self._client.send(request)
        except httpx.PoolTimeout:
            reason = "pool_timeout"
        except (TimeoutError, httpx.TimeoutException):
            reason = "timeout"
        except httpx.RequestError as exc:
            reason = type(exc).__name__
        # Raised outside the except block: the httpx exception (which holds the URL) must not be attached.
        raise ProviderError(service.platform, ErrorKind.UNAVAILABLE, reason=reason)


def _json_object(response: httpx.Response) -> dict[str, Any] | None:
    try:
        body = response.json()
    except ValueError:  # includes JSON and Unicode decoding errors
        return None
    return body if isinstance(body, dict) else None


def _retry_after(response: httpx.Response) -> float | None:
    """Seconds from a ``Retry-After`` header, which is either a number or a date. ``None`` if absent or unreadable."""
    value = response.headers.get("retry-after", "").strip()
    if value.isascii() and value.isdigit():
        seconds = float(value)
        return seconds if math.isfinite(seconds) else None
    try:
        when = parsedate_to_datetime(value)
    except ValueError:
        return None
    when = when if when.tzinfo else when.replace(tzinfo=UTC)
    return max(0.0, (when - datetime.now(UTC)).total_seconds())
