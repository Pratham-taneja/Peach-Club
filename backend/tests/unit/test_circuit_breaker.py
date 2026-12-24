"""Circuit breaker (plan F2/F4): the same behaviour in Redis (shared) and in memory (while Redis is down)."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

import pytest
from redis.asyncio import Redis
from redis.exceptions import TimeoutError as RedisTimeoutError

from app.core.circuit_breaker import CircuitBreakers, CircuitOpenError, Outcome
from app.core.redis import RedisCircuit, create_redis_client
from tests.redis_support import redis_url_or_skip

COOLDOWN = 0.15


def make(redis: Redis | None, **overrides: float) -> CircuitBreakers:
    options = {"threshold": 3, "window_seconds": 5.0, "cooldown_seconds": COOLDOWN, "probe_seconds": 5.0} | overrides
    return CircuitBreakers(redis, **options)  # type: ignore[arg-type]


@pytest.fixture(params=["redis", "memory"])
async def store(request: pytest.FixtureRequest) -> AsyncIterator[Redis | None]:
    if request.param == "memory":
        yield None
        return
    client = create_redis_client(redis_url_or_skip())
    await client.flushdb()
    yield client
    await client.flushdb()
    await client.aclose()


async def call(breakers: CircuitBreakers, outcome: Outcome, name: str = "instagram") -> None:
    await breakers.report(await breakers.acquire(name), outcome)


async def trip(breakers: CircuitBreakers) -> None:
    for _ in range(3):
        await call(breakers, Outcome.FAILURE)


async def test_opens_after_consecutive_failures_and_says_when_to_retry(store: Redis | None) -> None:
    breakers = make(store)
    await trip(breakers)
    with pytest.raises(CircuitOpenError) as caught:
        await breakers.acquire("instagram")
    assert 0 < caught.value.retry_after <= COOLDOWN


async def test_a_success_resets_the_count(store: Redis | None) -> None:
    breakers = make(store)
    for _ in range(3):
        await call(breakers, Outcome.FAILURE)
        await call(breakers, Outcome.FAILURE)
        await call(breakers, Outcome.SUCCESS)
    await breakers.acquire("instagram")  # still closed


async def test_failures_outside_the_window_are_forgotten(store: Redis | None) -> None:
    breakers = make(store, window_seconds=0.1)
    await call(breakers, Outcome.FAILURE)
    await call(breakers, Outcome.FAILURE)
    await asyncio.sleep(0.13)
    await call(breakers, Outcome.FAILURE)
    await breakers.acquire("instagram")


async def test_one_platform_never_blocks_another(store: Redis | None) -> None:
    breakers = make(store)
    await trip(breakers)
    await breakers.acquire("youtube")


async def test_after_the_cooldown_exactly_one_probe_goes_through(store: Redis | None) -> None:
    breakers = make(store)
    await trip(breakers)
    await asyncio.sleep(COOLDOWN + 0.03)
    results = await asyncio.gather(*(breakers.acquire("instagram") for _ in range(20)), return_exceptions=True)
    assert sum(isinstance(result, CircuitOpenError) for result in results) == 19


async def test_a_successful_probe_closes_it(store: Redis | None) -> None:
    breakers = make(store)
    await trip(breakers)
    await asyncio.sleep(COOLDOWN + 0.03)
    await call(breakers, Outcome.SUCCESS)
    await asyncio.gather(*(breakers.acquire("instagram") for _ in range(5)))


async def test_a_failed_probe_opens_it_again_at_once(store: Redis | None) -> None:
    breakers = make(store)
    await trip(breakers)
    await asyncio.sleep(COOLDOWN + 0.03)
    await call(breakers, Outcome.FAILURE)
    with pytest.raises(CircuitOpenError):
        await breakers.acquire("instagram")


async def test_an_abandoned_probe_lets_the_next_caller_try(store: Redis | None) -> None:
    breakers = make(store)
    await trip(breakers)
    await asyncio.sleep(COOLDOWN + 0.03)
    await call(breakers, Outcome.ABANDONED)  # e.g. the job was cancelled: we learned nothing
    assert (await breakers.acquire("instagram")).probe


async def test_a_crashed_probe_expires(store: Redis | None) -> None:
    breakers = make(store, probe_seconds=0.1)
    await trip(breakers)
    await asyncio.sleep(COOLDOWN + 0.03)
    await breakers.acquire("instagram")  # never reported: the worker died
    await asyncio.sleep(0.13)
    assert (await breakers.acquire("instagram")).probe


async def test_late_success_from_before_the_outage_does_not_close_it(store: Redis | None) -> None:
    breakers = make(store)
    slow = await breakers.acquire("instagram")
    await trip(breakers)
    await breakers.report(slow, Outcome.SUCCESS)
    with pytest.raises(CircuitOpenError):
        await breakers.acquire("instagram")


async def test_late_failures_from_before_the_outage_do_not_prolong_it(store: Redis | None) -> None:
    breakers = make(store)
    slow = [await breakers.acquire("instagram") for _ in range(3)]
    await trip(breakers)
    await asyncio.sleep(COOLDOWN * 0.7)
    for permit in slow:
        await breakers.report(permit, Outcome.FAILURE)
    await asyncio.sleep(COOLDOWN * 0.5)
    assert (await breakers.acquire("instagram")).probe


async def test_redis_state_is_shared_between_processes_and_expires(clean_redis: tuple[str, Redis]) -> None:
    _, client = clean_redis
    await trip(make(client))
    with pytest.raises(CircuitOpenError):
        await make(client).acquire("instagram")  # another process sees it
    keys = [key async for key in client.scan_iter("pc:cb:*")]
    assert keys
    for key in keys:
        assert await client.pttl(key) > 0  # nothing is left behind forever


class HungRedis:
    def __init__(self) -> None:
        self.calls = 0

    def register_script(self, _lua: str) -> object:
        async def run(*_: object, **__: object) -> object:
            self.calls += 1
            raise RedisTimeoutError("timed out")

        return run


async def test_redis_outage_falls_back_to_memory_without_waiting_every_time() -> None:
    redis = HungRedis()
    breakers = CircuitBreakers(redis, RedisCircuit(cooldown_seconds=60), threshold=3)  # type: ignore[arg-type]
    await trip(breakers)
    with pytest.raises(CircuitOpenError):
        await breakers.acquire("instagram")
    assert redis.calls == 1


async def test_stays_closed_to_others_for_as_long_as_the_probe_runs(store: Redis | None) -> None:
    breakers = make(store, window_seconds=0.1)
    await trip(breakers)
    await asyncio.sleep(COOLDOWN + 0.03)
    await breakers.acquire("instagram")  # a slow probe, longer than cooldown + window
    await asyncio.sleep(0.25)
    with pytest.raises(CircuitOpenError):
        await breakers.acquire("instagram")


@pytest.mark.parametrize("late", list(Outcome))
async def test_an_outdated_probe_no_longer_decides(store: Redis | None, late: Outcome) -> None:
    breakers = make(store, probe_seconds=0.1)
    await trip(breakers)
    await asyncio.sleep(COOLDOWN + 0.03)
    outdated = await breakers.acquire("instagram")
    await asyncio.sleep(0.13)  # it took too long, so another caller became the probe
    current = await breakers.acquire("instagram")
    await breakers.report(outdated, late)
    with pytest.raises(CircuitOpenError):
        await breakers.acquire("instagram")
    await breakers.report(current, Outcome.SUCCESS)
    assert not (await breakers.acquire("instagram")).probe


async def test_a_success_that_started_before_the_failures_does_not_reset_them(store: Redis | None) -> None:
    breakers = make(store)
    slow = await breakers.acquire("instagram")
    await call(breakers, Outcome.FAILURE)
    await call(breakers, Outcome.FAILURE)
    await breakers.report(slow, Outcome.SUCCESS)
    await call(breakers, Outcome.FAILURE)
    with pytest.raises(CircuitOpenError):
        await breakers.acquire("instagram")


async def test_a_permit_from_memory_never_changes_the_shared_state(clean_redis: tuple[str, Redis]) -> None:
    _, client = clean_redis
    circuit = RedisCircuit(cooldown_seconds=0.25)
    options = {"threshold": 1, "cooldown_seconds": 0.1, "probe_seconds": 5.0}
    recovering = CircuitBreakers(client, circuit, **options)  # type: ignore[arg-type]
    circuit.record_failure()  # this process can't reach Redis for a moment
    await call(recovering, Outcome.FAILURE)
    await asyncio.sleep(0.12)
    probe = await recovering.acquire("instagram")
    await asyncio.sleep(0.15)  # Redis is back
    others = make(client, threshold=1, cooldown_seconds=5.0)
    await call(others, Outcome.FAILURE)
    await recovering.report(probe, Outcome.SUCCESS)
    with pytest.raises(CircuitOpenError):
        await others.acquire("instagram")


async def test_failures_still_count_when_redis_dies_between_asking_and_reporting() -> None:
    circuit = RedisCircuit(cooldown_seconds=60)
    client = create_redis_client(redis_url_or_skip())
    breakers = CircuitBreakers(client, circuit, threshold=3)
    permits = [await breakers.acquire("dies-midway") for _ in range(3)]
    circuit.record_failure()
    for permit in permits:
        await breakers.report(permit, Outcome.FAILURE)
    with pytest.raises(CircuitOpenError):
        await breakers.acquire("dies-midway")
    await client.aclose()
