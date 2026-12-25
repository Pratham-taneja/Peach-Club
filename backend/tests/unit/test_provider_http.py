"""Provider HTTP client: retries, timeouts, error mapping, circuit breaker, and no secrets in logs or errors."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime

import httpx
import pytest
import respx
from structlog.testing import CapturingLogger

from app.core.circuit_breaker import CircuitBreakers
from app.modules.social.providers.base import ErrorKind, Platform, ProviderError, TokenSet
from app.modules.social.providers.http import ProviderHttp, Service, classify_status, create_http_client

URL = "https://platform.example/data"
SERVICE = Service(Platform.YOUTUBE, "youtube", classify_status)
OK = httpx.Response(200, json={"ok": True})


class Sleeps(list[float]):
    async def __call__(self, seconds: float) -> None:
        self.append(seconds)


@pytest.fixture
def sleeps() -> Sleeps:
    return Sleeps()


@pytest.fixture
def logs(monkeypatch: pytest.MonkeyPatch) -> CapturingLogger:
    """What this module logs, before any redaction: the code itself must not pass secrets on."""
    logger = CapturingLogger()
    monkeypatch.setattr("app.modules.social.providers.http.log", logger)
    return logger


@pytest.fixture
async def http(sleeps: Sleeps) -> AsyncIterator[ProviderHttp]:
    async with create_http_client() as client:
        yield ProviderHttp(client, CircuitBreakers(None, threshold=3), sleep=sleeps)


async def fail(http: ProviderHttp, **options: object) -> ProviderError:
    with pytest.raises(ProviderError) as caught:
        await http.request(SERVICE, "GET", URL, **options)  # type: ignore[arg-type]
    return caught.value


@respx.mock
async def test_returns_json_and_sends_the_token_only_in_the_header(http: ProviderHttp) -> None:
    route = respx.get(URL).mock(return_value=OK)
    assert await http.request(SERVICE, "GET", URL, params={"part": "id"}, token="t0ken") == {"ok": True}
    sent = route.calls.last.request
    assert sent.headers["authorization"] == "Bearer t0ken"
    assert str(sent.url) == f"{URL}?part=id"


@respx.mock
@pytest.mark.parametrize("status", [500, 502, 503, 429])
async def test_retries_twice_then_succeeds(http: ProviderHttp, sleeps: Sleeps, status: int) -> None:
    route = respx.get(URL).mock(side_effect=[httpx.Response(status), httpx.Response(status), OK])
    assert await http.request(SERVICE, "GET", URL) == {"ok": True}
    assert route.call_count == 3
    assert len(sleeps) == 2
    assert 0 < sleeps[0] < sleeps[1] <= 2  # backs off


@respx.mock
@pytest.mark.parametrize(("status", "kind"), [(503, ErrorKind.UNAVAILABLE), (429, ErrorKind.RATE_LIMITED)])
async def test_gives_up_after_three_attempts(http: ProviderHttp, status: int, kind: ErrorKind) -> None:
    route = respx.get(URL).respond(status)
    error = await fail(http)
    assert (error.kind, error.status_code, error.transient, error.auth_error) == (kind, status, True, False)
    assert route.call_count == 3


@respx.mock
@pytest.mark.parametrize(
    ("status", "kind"),
    [(400, ErrorKind.REJECTED), (401, ErrorKind.AUTH), (403, ErrorKind.REJECTED), (302, ErrorKind.REJECTED)],
)
async def test_client_errors_are_not_retried(http: ProviderHttp, status: int, kind: ErrorKind) -> None:
    route = respx.get(URL).respond(status, headers={"location": "https://evil.example/"})
    error = await fail(http, token="t")
    assert (error.kind, error.auth_error, error.transient) == (kind, kind is ErrorKind.AUTH, False)
    assert route.call_count == 1


@respx.mock
async def test_single_use_requests_are_never_repeated(http: ProviderHttp) -> None:
    # An OAuth code works once: repeating the exchange turns "try again" into a confusing "code already used".
    route = respx.get(URL).respond(503)
    await fail(http, retry=False)
    assert route.call_count == 1


@respx.mock
async def test_short_retry_after_is_respected(http: ProviderHttp, sleeps: Sleeps) -> None:
    respx.get(URL).mock(side_effect=[httpx.Response(429, headers={"retry-after": "3"}), OK] * 5)
    for _ in range(5):
        await http.request(SERVICE, "GET", URL)
    assert all(3 < seconds < 4 for seconds in sleeps)
    assert len(set(sleeps)) == 5  # not all at the same moment


@respx.mock
@pytest.mark.parametrize("as_date", [False, True])
async def test_long_retry_after_is_reported_instead_of_blocking_a_worker(http: ProviderHttp, as_date: bool) -> None:
    value = format_datetime(datetime.now(UTC) + timedelta(seconds=3600), usegmt=True) if as_date else "3600"
    route = respx.get(URL).respond(429, headers={"retry-after": value})
    error = await fail(http)
    assert error.retry_after == pytest.approx(3600, abs=2)
    assert route.call_count == 1


@respx.mock
@pytest.mark.parametrize("value", ["soon", "-5", "", "9" * 400])
async def test_unreadable_retry_after_uses_the_normal_backoff(http: ProviderHttp, sleeps: Sleeps, value: str) -> None:
    respx.get(URL).mock(side_effect=[httpx.Response(503, headers={"retry-after": value}), OK])
    assert await http.request(SERVICE, "GET", URL) == {"ok": True}
    assert len(sleeps) == 1
    assert 0.5 <= sleeps[0] <= 0.9


@respx.mock
@pytest.mark.parametrize("exception", [httpx.ReadTimeout, httpx.ConnectTimeout, httpx.ConnectError, httpx.ReadError])
async def test_network_failures_become_unavailable(http: ProviderHttp, exception: type[httpx.RequestError]) -> None:
    route = respx.get(URL).mock(side_effect=exception("boom"))
    error = await fail(http)
    assert error.kind is ErrorKind.UNAVAILABLE
    assert route.call_count == 1  # spec section 10: retries on 5xx/429 only


@respx.mock
async def test_a_response_that_trickles_in_forever_is_cut_off() -> None:
    async def slow(_: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return OK

    respx.get(URL).mock(side_effect=slow)
    async with create_http_client() as client:
        http = ProviderHttp(client, CircuitBreakers(None), attempt_timeout_seconds=0.05)
        assert (await fail(http)).reason == "timeout"


@respx.mock
@pytest.mark.parametrize("body", [b"<html>Maintenance</html>", b"", b"[1, 2]", b"\xff\xfe"])
async def test_a_200_that_is_not_a_json_object_is_an_outage_not_a_crash(http: ProviderHttp, body: bytes) -> None:
    respx.get(URL).respond(200, content=body)
    assert (await fail(http)).kind is ErrorKind.UNAVAILABLE


@respx.mock
async def test_an_outage_opens_the_breaker_and_stops_calling(http: ProviderHttp) -> None:
    route = respx.get(URL).respond(503)
    for _ in range(3):
        await fail(http)
    calls = route.call_count
    error = await fail(http)
    assert (error.kind, error.reason) == (ErrorKind.UNAVAILABLE, "circuit_open")
    assert error.retry_after is not None
    assert error.retry_after > 0
    assert route.call_count == calls


@respx.mock
@pytest.mark.parametrize("status", [400, 401, 429])
async def test_one_creators_errors_never_open_the_breaker_for_everyone(http: ProviderHttp, status: int) -> None:
    route = respx.get(URL).respond(status)
    for _ in range(10):
        await fail(http, retry=False)
    assert route.call_count == 10


@respx.mock
async def test_our_own_full_connection_pool_is_not_blamed_on_the_platform(http: ProviderHttp) -> None:
    route = respx.get(URL).mock(side_effect=httpx.PoolTimeout("full"))
    for _ in range(10):
        assert (await fail(http)).transient
    assert route.call_count == 10


@respx.mock
async def test_cancelling_a_probe_frees_it_for_the_next_caller() -> None:
    async def hang(_: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return OK

    route = respx.get(URL).respond(503)
    async with create_http_client() as client:
        http = ProviderHttp(client, CircuitBreakers(None, threshold=2, cooldown_seconds=0.05), sleep=Sleeps())
        await fail(http)
        await fail(http)
        await asyncio.sleep(0.06)
        route.mock(side_effect=hang)
        task = asyncio.create_task(http.request(SERVICE, "GET", URL))
        await asyncio.sleep(0.02)
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        # The next caller is the probe: a single failure reopens the circuit, which a closed one would tolerate.
        route.mock(return_value=httpx.Response(503), side_effect=None)
        assert (await fail(http)).reason != "circuit_open"
        assert (await fail(http)).reason == "circuit_open"


@respx.mock
@pytest.mark.parametrize(
    "make",
    [
        lambda: httpx.Response(400, json={"echo": "SECRET"}),
        lambda: httpx.ReadTimeout("SECRET", request=httpx.Request("GET", f"{URL}?access_token=SECRET")),
    ],
)
async def test_errors_and_logs_never_contain_tokens_or_urls(
    http: ProviderHttp, logs: CapturingLogger, make: Callable[[], httpx.Response | Exception]
) -> None:
    respx.get(URL).mock(side_effect=[make()])
    error = await fail(http, params={"access_token": "SECRET"}, token="SECRET")
    assert len(logs.calls) == 1
    assert "SECRET" not in f"{error!r} {error} {error.__dict__} {logs.calls}"
    assert error.__cause__ is None
    assert error.__context__ is None  # an httpx exception would carry the URL into tracebacks


def test_printing_a_token_set_never_shows_the_tokens() -> None:
    tokens = TokenSet("SECRET-access", expires_at=datetime.now(UTC), refresh_token="SECRET-refresh")
    assert "SECRET" not in f"{tokens} {tokens!r}"


@respx.mock
async def test_retry_after_zero_still_backs_off(http: ProviderHttp, sleeps: Sleeps) -> None:
    respx.get(URL).mock(side_effect=[httpx.Response(429, headers={"retry-after": "0"}), OK])
    await http.request(SERVICE, "GET", URL)
    assert sleeps[0] >= 0.5  # otherwise every worker would retry in the same instant


@respx.mock
async def test_our_own_misconfiguration_is_logged_as_an_error(logs: CapturingLogger) -> None:
    service = Service(Platform.YOUTUBE, "youtube", lambda *_: (ErrorKind.MISCONFIGURED, "invalid_client"))
    respx.get(URL).respond(401)
    async with create_http_client() as client:
        with pytest.raises(ProviderError):
            await ProviderHttp(client, CircuitBreakers(None)).request(service, "GET", URL)
    assert [call.method_name for call in logs.calls] == ["error"]


@respx.mock
async def test_congestion_on_a_retry_does_not_hide_the_outage_before_it() -> None:
    route = respx.get(URL).mock(side_effect=[httpx.Response(503), httpx.PoolTimeout("x")])
    async with create_http_client() as client:
        http = ProviderHttp(client, CircuitBreakers(None, threshold=1), sleep=Sleeps())
        assert (await fail(http)).status_code == 503
        assert (await fail(http)).reason == "circuit_open"
    assert route.call_count == 2
