"""Circuit breaker for outside services such as Instagram and YouTube (plan failsafe F2).

When a platform is down, every call would otherwise wait for a timeout and pile up. After ``threshold`` failures in
a row (within ``window_seconds``) the breaker *opens*: calls fail at once for ``cooldown_seconds``. Then one *probe*
call is let through. If it succeeds, everything resumes; if not, the breaker opens again.

    permit = await breakers.acquire("instagram")     # raises CircuitOpenError while open
    ...call the platform...
    await breakers.report(permit, Outcome.SUCCESS)   # always report, also on failure or cancellation

The state lives in Redis, so all API and worker processes share it. While Redis is down (F4), each process keeps its
own state in memory: less precise, but platform calls keep working.
"""

from __future__ import annotations

import time
import uuid
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

import structlog
from redis.asyncio import Redis
from redis.exceptions import RedisError

from app.core.redis import RedisCircuit

log = structlog.get_logger(__name__)


class Outcome(StrEnum):
    SUCCESS = "success"  # the service answered, even if it refused this particular request
    FAILURE = "failure"  # the service is down or not answering
    ABANDONED = "abandoned"  # no verdict, e.g. the job was cancelled


class CircuitOpenError(Exception):
    def __init__(self, name: str, retry_after: float) -> None:
        super().__init__(f"Circuit {name!r} is open")
        self.retry_after = retry_after


@dataclass(frozen=True, slots=True)
class Permit:
    """Permission for one call. Its outcome goes back to the store (Redis or memory) that issued it."""

    name: str
    shared: bool  # issued by Redis
    failures_seen: int = 0  # failures counted when the call started
    probe_id: str | None = None  # set on the single test call after a cooldown; its outcome decides

    @property
    def probe(self) -> bool:
        return self.probe_id is not None


# Keys share a {hash tag}, so the scripts also work on a clustered Redis. Every key has an expiry.
# `state` holds the time (ms, Redis clock) at which the cooldown ends. It exists from opening until a probe succeeds.
# `probe` holds the id of the current probe. An outdated probe (it took too long and was replaced) changes nothing.

# ARGV: probe ms, window ms, new probe id.
# Returns {status, number}: 0 closed (failures so far), 1 probe, 2 open (ms until the next try).
_ACQUIRE_LUA = """
local open_until = tonumber(redis.call("GET", KEYS[1]))
if not open_until then
    return {0, tonumber(redis.call("GET", KEYS[2]) or 0)}
end
local t = redis.call("TIME")
local now = t[1] * 1000 + math.floor(t[2] / 1000)
if now < open_until then
    return {2, open_until - now}
end
if redis.call("SET", KEYS[3], ARGV[3], "NX", "PX", ARGV[1]) then
    -- Outlive the probe: if `state` expired first, everyone would be let through while it still runs.
    redis.call("PEXPIRE", KEYS[1], ARGV[1] + ARGV[2])
    return {1, 0}
end
return {2, math.max(1, redis.call("PTTL", KEYS[3]))}
"""

# ARGV: threshold, window ms, cooldown ms, probe id or "". Returns 1 if this opened the circuit.
_FAILURE_LUA = """
if ARGV[4] ~= "" then
    if redis.call("GET", KEYS[3]) ~= ARGV[4] then return 0 end
else
    if redis.call("EXISTS", KEYS[1]) == 1 then return 0 end
    local failures = redis.call("INCR", KEYS[2])
    if failures == 1 then redis.call("PEXPIRE", KEYS[2], ARGV[2]) end
    if failures < tonumber(ARGV[1]) then return 0 end
end
local t = redis.call("TIME")
local now = t[1] * 1000 + math.floor(t[2] / 1000)
redis.call("SET", KEYS[1], string.format("%.0f", now + ARGV[3]), "PX", ARGV[3] + ARGV[2])
redis.call("DEL", KEYS[2], KEYS[3])
return 1
"""

# ARGV: probe id, "1" to close the circuit or "0" to only free the probe. Returns 1 if this closed the circuit.
_END_PROBE_LUA = """
if redis.call("GET", KEYS[3]) ~= ARGV[1] then return 0 end
if ARGV[2] == "1" then
    redis.call("DEL", KEYS[1], KEYS[2], KEYS[3])
    return 1
end
redis.call("DEL", KEYS[3])
return 0
"""


@dataclass(slots=True)
class _LocalState:
    failures: int = 0
    window_ends: float = 0.0
    open_until: float | None = None
    probe_id: str | None = None
    probe_until: float = 0.0


class CircuitBreakers:
    """One breaker per service name, created on first use."""

    def __init__(
        self,
        redis: Redis | None,
        redis_circuit: RedisCircuit | None = None,
        *,
        threshold: int = 5,
        window_seconds: float = 60.0,
        cooldown_seconds: float = 30.0,
        probe_seconds: float = 75.0,  # longer than the slowest provider call, including its retries
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._redis = redis
        self._redis_circuit = redis_circuit or RedisCircuit()
        self._threshold = threshold
        self._window = window_seconds
        self._cooldown = cooldown_seconds
        self._probe = probe_seconds
        self._clock = clock
        self._local: defaultdict[str, _LocalState] = defaultdict(_LocalState)
        if redis is not None:
            self._acquire_script = redis.register_script(_ACQUIRE_LUA)
            self._failure_script = redis.register_script(_FAILURE_LUA)
            self._end_probe_script = redis.register_script(_END_PROBE_LUA)

    async def acquire(self, name: str) -> Permit:
        if self._redis is not None and not self._redis_circuit.is_open:
            probe_id = uuid.uuid4().hex
            try:
                status, number = await self._acquire_script(
                    keys=_keys(name), args=[_ms(self._probe), _ms(self._window), probe_id]
                )
            except RedisError as exc:
                self._redis_failed(exc)
            else:
                if int(status) == 2:
                    raise CircuitOpenError(name, int(number) / 1000)
                if int(status) == 1:
                    return Permit(name, shared=True, probe_id=probe_id)
                return Permit(name, shared=True, failures_seen=int(number))
        return self._acquire_local(name)

    async def report(self, permit: Permit, outcome: Outcome) -> None:
        if permit.shared:
            await self._report_shared(permit, outcome)
        else:
            self._report_local(permit, outcome)

    async def _report_shared(self, permit: Permit, outcome: Outcome) -> None:
        if self._redis is not None and not self._redis_circuit.is_open:
            try:
                await self._report_redis(self._redis, permit, outcome)
                return
            except RedisError as exc:
                self._redis_failed(exc)
        # Redis died during the call. An ordinary failure still counts, in memory. A probe's result is dropped: it
        # frees itself in Redis after `probe_seconds`.
        if outcome is Outcome.FAILURE and not permit.probe:
            self._report_local(permit, outcome)

    async def _report_redis(self, redis: Redis, permit: Permit, outcome: Outcome) -> None:
        keys = _keys(permit.name)
        if outcome is Outcome.FAILURE:
            args: list[str | int] = [self._threshold, _ms(self._window), _ms(self._cooldown), permit.probe_id or ""]
            if int(await self._failure_script(keys=keys, args=args)):
                self._log_opened(permit.name)
        elif permit.probe_id is not None:
            close = "1" if outcome is Outcome.SUCCESS else "0"
            if int(await self._end_probe_script(keys=keys, args=[permit.probe_id, close])):
                _log_closed(permit.name)
        elif outcome is Outcome.SUCCESS and permit.failures_seen:
            await redis.delete(keys[1])

    def _acquire_local(self, name: str) -> Permit:
        state, now = self._local[name], self._clock()
        if state.open_until is None:
            return Permit(name, shared=False, failures_seen=state.failures)
        blocked_until = max(state.open_until, state.probe_until)
        if now < blocked_until:
            raise CircuitOpenError(name, blocked_until - now)
        state.probe_id, state.probe_until = uuid.uuid4().hex, now + self._probe
        return Permit(name, shared=False, probe_id=state.probe_id)

    def _report_local(self, permit: Permit, outcome: Outcome) -> None:
        state = self._local[permit.name]
        if permit.probe:
            if permit.probe_id != state.probe_id:
                return  # outdated: another probe has taken over
            if outcome is Outcome.SUCCESS:
                self._local[permit.name] = _LocalState()
                _log_closed(permit.name)
            elif outcome is Outcome.FAILURE:
                self._open_local(permit.name)
            else:
                state.probe_id, state.probe_until = None, 0.0
        elif outcome is Outcome.FAILURE:
            self._count_local_failure(permit.name, state)
        elif outcome is Outcome.SUCCESS and permit.failures_seen:
            state.failures = 0

    def _count_local_failure(self, name: str, state: _LocalState) -> None:
        if state.open_until is not None:
            return  # already open: a late failure must not prolong it
        now = self._clock()
        if now >= state.window_ends:
            state.failures, state.window_ends = 0, now + self._window
        state.failures += 1
        if state.failures >= self._threshold:
            self._open_local(name)

    def _open_local(self, name: str) -> None:
        self._local[name] = _LocalState(open_until=self._clock() + self._cooldown)
        self._log_opened(name)

    def _log_opened(self, name: str) -> None:
        log.error("circuit_opened", service=name, cooldown_seconds=self._cooldown)

    def _redis_failed(self, exc: RedisError) -> None:
        self._redis_circuit.record_failure()
        log.warning("circuit_breaker_redis_fallback", error_type=type(exc).__name__)


def _log_closed(name: str) -> None:
    log.info("circuit_closed", service=name)


def _keys(name: str) -> list[str]:
    return [f"pc:cb:{{{name}}}:{part}" for part in ("state", "failures", "probe")]


def _ms(seconds: float) -> int:
    return max(1, round(seconds * 1000))
