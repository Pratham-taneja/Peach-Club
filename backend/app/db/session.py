"""Async engine and sessions (spec section 8.2, plan F5 and D3).

One :class:`Database` per process, created at startup and stored on ``app.state.db``. It never connects at import
or construction time; the pool opens connections on first use. Request handlers get a session through the
:func:`get_session` dependency.

Behaviour under load and failure:

- ``pool_pre_ping`` drops dead connections (e.g. after an Aurora writer failover) before handing them out.
- ``pool_timeout`` is short: when the pool is exhausted, a request fails fast with a 503 instead of queueing.
- The server-side ``statement_timeout`` lives on the database role (``scripts/db_roles.sql``), so it also holds
  behind RDS Proxy; ``command_timeout`` is a client-side backstop.
- ``DB_STATEMENT_CACHE_SIZE=0`` turns off prepared-statement caching for poolers (RDS Proxy / pgbouncer).
"""

from __future__ import annotations

import ssl
import uuid
from collections.abc import AsyncIterator
from typing import Any

import asyncpg
from fastapi import Request
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from app.core.config import DbSslMode, Settings
from app.core.errors import AppError, DependencyUnavailableError, ErrorCode
from app.db.credentials import CredentialSource, DatabaseConfigError, SecretsManagerCredentials, UrlCredentials

POOL_RECYCLE_SECONDS = 1800  # spec section 8.2


def build_ssl_context(settings: Settings) -> ssl.SSLContext | bool:
    """``verify-full``: TLS 1.2+, certificate checked against the CA bundle, host name checked. ``disable``: no TLS."""
    if settings.db_ssl_mode is not DbSslMode.VERIFY_FULL:
        return False
    try:
        context = ssl.create_default_context(cafile=settings.db_ssl_root_cert)
    except OSError as exc:
        raise DatabaseConfigError(f"Can't load DB_SSL_ROOT_CERT ({exc.strerror}).") from None
    context.minimum_version = ssl.TLSVersion.TLSv1_2
    context.check_hostname = True
    context.verify_mode = ssl.CERT_REQUIRED
    return context


def app_credentials(settings: Settings) -> CredentialSource | None:
    """Credentials for the API/worker role (``peachclub_app``), or ``None`` when no database is configured."""
    if settings.database_url is not None:
        return UrlCredentials(settings.database_url)
    if settings.db_secret_arn:
        return SecretsManagerCredentials(settings.db_secret_arn, settings.aws_region, settings.db_secret_cache_seconds)
    return None


def migration_credentials(settings: Settings) -> CredentialSource:
    """Credentials for the DDL role (``peachclub_migrator``), used only by Alembic."""
    if settings.migration_database_url is not None:
        return UrlCredentials(settings.migration_database_url)
    if settings.migration_db_secret_arn:
        return SecretsManagerCredentials(
            settings.migration_db_secret_arn, settings.aws_region, settings.db_secret_cache_seconds
        )
    raise DatabaseConfigError("Migrations need MIGRATION_DATABASE_URL or MIGRATION_DB_SECRET_ARN.")


class Database:
    def __init__(
        self,
        credentials: CredentialSource,
        settings: Settings,
        *,
        pool_size: int | None = None,
        max_overflow: int | None = None,
    ) -> None:
        self._credentials = credentials
        cache_size = settings.db_statement_cache_size
        self._connect_kwargs: dict[str, Any] = {
            "ssl": build_ssl_context(settings),
            "timeout": settings.db_connect_timeout_seconds,
            "command_timeout": settings.db_command_timeout_seconds,
            "statement_cache_size": cache_size,
        }
        self._adapter_kwargs: dict[str, Any] = {"prepared_statement_cache_size": cache_size}
        if cache_size == 0:
            # Behind a transaction pooler, a named prepared statement may land on another server connection.
            # Unique names avoid "prepared statement already exists" errors (SQLAlchemy's pgbouncer recipe).
            self._adapter_kwargs["prepared_statement_name_func"] = lambda: f"__asyncpg_{uuid.uuid4()}__"

        self.engine: AsyncEngine = create_async_engine(
            "postgresql+asyncpg://",
            creator=self._creator,
            pool_size=pool_size if pool_size is not None else settings.db_pool_size,
            max_overflow=max_overflow if max_overflow is not None else settings.db_max_overflow,
            pool_timeout=settings.db_pool_timeout_seconds,
            pool_recycle=POOL_RECYCLE_SECONDS,
            pool_pre_ping=True,
            hide_parameters=True,  # else errors quote the values: handles, usernames, encrypted tokens
        )
        self.sessionmaker = async_sessionmaker(self.engine, expire_on_commit=False)

    def _creator(self) -> Any:
        # SQLAlchemy's documented way to pass adapter options together with a custom async connect function.
        dbapi: Any = self.engine.sync_engine.dialect.dbapi
        return dbapi.connect(async_creator_fn=self._connect, **self._adapter_kwargs)

    async def _connect(self) -> asyncpg.Connection:
        try:
            credentials = await self._credentials.get()
            try:
                return await asyncpg.connect(**credentials.connect_kwargs(), **self._connect_kwargs)
            except asyncpg.InvalidPasswordError:
                # Most likely a rotated password: re-read the secret once and retry.
                self._credentials.invalidate()
                fresh = await self._credentials.get()
                if fresh == credentials:
                    raise
                return await asyncpg.connect(**fresh.connect_kwargs(), **self._connect_kwargs)
        except (OSError, TimeoutError) as exc:
            # Network-level failures surface raw from asyncpg; give them one type the API maps to 503.
            raise DependencyUnavailableError(f"database connect failed: {type(exc).__name__}") from exc

    async def ping(self) -> None:
        async with self.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))

    async def dispose(self) -> None:
        await self.engine.dispose()


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: one session per request, closed afterwards. Services commit explicitly."""
    database: Database | None = request.app.state.db
    if database is None:
        raise AppError(ErrorCode.SERVICE_UNAVAILABLE, "The service is temporarily unavailable.", 503)
    async with database.sessionmaker() as session:
        yield session
