"""The background worker: ``python -m app.worker`` (docs/M6-DESIGN.md section 2).

A separate process from the same image as the API. Every few seconds it claims due accounts from Postgres and syncs
them, a limited number at a time; once an hour it erases what is due. Run as many workers as needed: they never take
the same account. ``--check`` says whether the worker in this container is alive (used as its health check).
"""

from __future__ import annotations

import asyncio
import signal
import sys
import tempfile
import time
from pathlib import Path

import structlog

from app.core.circuit_breaker import CircuitBreakers
from app.core.config import Settings, get_settings
from app.core.crypto import build_token_cipher
from app.core.flags import DbFlagSource, FeatureFlags, FlagSource
from app.core.logging import configure_logging
from app.core.redis import RedisCircuit, create_redis_client
from app.db.schema import SchemaGate
from app.db.session import Database, app_credentials
from app.modules.social import removal, schedule
from app.modules.social.providers import open_providers
from app.modules.social.providers.base import Platform
from app.modules.social.schedule import Claim
from app.modules.social.sync import Result, SyncContext, sync_account

log = structlog.get_logger(__name__)

POLL_SECONDS = 5.0
SLOTS = {Platform.YOUTUBE: 8, Platform.INSTAGRAM: 4}  # accounts at a time, per process
KEPT_FOR_FIRST = 2  # of those, never used by routine syncs
QUOTA_PAUSE_SECONDS = 15 * 60.0
PURGE_EVERY_SECONDS = 3600.0
STOP_SECONDS = 20.0  # to finish running syncs; containers get 30 s before they are killed
HAND_BACK_SECONDS = 5.0  # after that, to give up the claims of the rest
POOL_SIZE = 5  # database connections: most of a sync is waiting for the platform
HEARTBEAT = Path(tempfile.gettempdir()) / "peachclub-worker-alive"
MAX_SILENCE_SECONDS = 120.0


class Worker:
    def __init__(self, ctx: SyncContext, flags: FlagSource, *, heartbeat: Path = HEARTBEAT) -> None:
        self._ctx = ctx
        self._flags = flags
        self._heartbeat = heartbeat
        self._jobs: dict[asyncio.Task[None], Claim] = {}
        self._purging: asyncio.Task[None] | None = None
        self._next_purge = 0.0
        self._paused: dict[tuple[Platform, bool], float] = {}  # (platform, first syncs?) -> until

    async def run(self, stop: asyncio.Event) -> None:
        """Until ``stop`` is set. An outage is logged and waited out."""
        while not stop.is_set():
            try:
                await self.tick()
            except Exception as error:
                log.error("worker_tick_failed", error_type=type(error).__name__)
            try:
                await asyncio.wait_for(stop.wait(), POLL_SECONDS)
            except TimeoutError:
                continue
        await self.finish(timeout=STOP_SECONDS)

    async def tick(self) -> None:
        self._heartbeat.touch()
        self._purge_if_due()  # also while syncing is switched off: we promised a date
        flags = await self._flags.get()
        if not flags.sync_enabled:
            return
        enabled = {Platform.YOUTUBE: flags.youtube_enabled, Platform.INSTAGRAM: flags.instagram_enabled}
        for platform in self._ctx.providers:
            if enabled[platform]:
                await self._claim(platform, first=True, free=SLOTS[platform] - self.busy(platform))
                await self._claim(platform, first=False, free=SLOTS[platform] - KEPT_FOR_FIRST - self.busy(platform))

    def _purge_if_due(self) -> None:
        if time.monotonic() >= self._next_purge and (self._purging is None or self._purging.done()):
            self._next_purge = time.monotonic() + PURGE_EVERY_SECONDS
            self._purging = asyncio.create_task(self._purge())

    async def _purge(self) -> None:
        try:
            await removal.purge(self._ctx.db, youtube_terms=self._ctx.settings.yt_reporting_terms_accepted)
        except Exception as error:
            log.error("purge_failed", error_type=type(error).__name__)  # alert on this if it repeats

    async def _claim(self, platform: Platform, *, first: bool, free: int) -> None:
        if time.monotonic() < self._paused.get((platform, first), 0):
            return
        for claim in await schedule.claim(self._ctx.db, platform, limit=free, first=first):
            job = asyncio.create_task(self._sync(claim))
            self._jobs[job] = claim
            job.add_done_callback(self._jobs.pop)

    async def _sync(self, claim: Claim) -> None:
        try:
            result = await sync_account(self._ctx, claim)
        except Exception as error:  # the database is away; the lease ends by itself
            log.error("sync_not_saved", account_id=str(claim.id), error_type=type(error).__name__)
            return
        if result is Result.NO_QUOTA:  # don't claim the rest only to put them back
            self._paused[claim.platform, claim.first] = time.monotonic() + QUOTA_PAUSE_SECONDS

    def busy(self, platform: Platform) -> int:
        return sum(claim.platform is platform for claim in self._jobs.values())

    async def finish(self, *, timeout: float) -> None:  # noqa: ASYNC109 - it is a limit for us, not for the caller
        """Let running syncs end, then hand the rest back. The purge can break off anywhere."""
        running = [*self._jobs, *([self._purging] if self._purging else [])]
        if not running:
            return
        _, unfinished = await asyncio.wait(running, timeout=timeout)
        for job in unfinished:
            job.cancel()
        if unfinished:  # with a limit: if the database hangs too, the leases end by themselves
            await asyncio.wait(unfinished, timeout=HAND_BACK_SECONDS)


async def _wait_for_schema(database: Database, stop: asyncio.Event) -> None:
    """A deploy may start the worker while the migration is still running."""
    gate = SchemaGate(database)
    while not stop.is_set():
        try:
            await gate.check()
            break
        except Exception as error:
            log.warning("worker_waits_for_database", error_type=type(error).__name__)
            await asyncio.sleep(POLL_SECONDS)


async def main(settings: Settings) -> None:
    configure_logging(settings.log_level, json=not settings.is_development)
    credentials = app_credentials(settings)
    if credentials is None or not settings.token_cipher_configured:
        raise SystemExit("The worker needs a database and token encryption keys.")
    stop = asyncio.Event()
    for name in (signal.SIGTERM, signal.SIGINT):
        asyncio.get_running_loop().add_signal_handler(name, stop.set)

    database = Database(credentials, settings, pool_size=POOL_SIZE, max_overflow=0)
    redis = create_redis_client(settings.redis_url.get_secret_value()) if settings.redis_url else None
    try:
        await _wait_for_schema(database, stop)
        cipher = await build_token_cipher(settings)
        async with open_providers(settings, CircuitBreakers(redis, RedisCircuit())) as providers:
            flags = DbFlagSource(database.sessionmaker, defaults=FeatureFlags.from_settings(settings))
            worker = Worker(SyncContext(settings, providers, database.sessionmaker, cipher), flags)
            log.info("worker_started", platforms=[platform.value for platform in providers])
            await worker.run(stop)
    finally:
        if redis is not None:
            await redis.aclose()
        await database.dispose()
    log.info("worker_stopped")


def is_alive(heartbeat: Path = HEARTBEAT, *, max_age_seconds: float = MAX_SILENCE_SECONDS) -> bool:
    try:
        return time.time() - heartbeat.stat().st_mtime < max_age_seconds
    except FileNotFoundError:
        return False


if __name__ == "__main__":
    if "--check" in sys.argv:
        sys.exit(0 if is_alive() else 1)
    asyncio.run(main(get_settings()))
