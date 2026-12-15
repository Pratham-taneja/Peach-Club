"""Alembic environment: async engine, migrator credentials, and a Postgres advisory lock.

Plan F6: the one-off ``migrate`` task runs ``alembic upgrade head`` before the worker and API are deployed.
The advisory lock means two deploys started at once can't migrate concurrently; the second waits, then finds
nothing left to do. ``lock_timeout`` stops a DDL statement from queueing behind a long transaction and blocking
all application traffic on that table meanwhile; the migration fails instead and can be retried.

Tests pass an open connection through ``config.attributes["connection"]``.
"""

from __future__ import annotations

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection, text

from app.core.config import get_settings
from app.db.models import Base
from app.db.session import Database, migration_credentials

MIGRATION_LOCK_KEY = 0x5045_4143_4801  # arbitrary constant, shared by every migrate run
DDL_LOCK_TIMEOUT = "5s"

config = context.config
target_metadata = Base.metadata
if config.config_file_name is not None and config.attributes.get("connection") is None:
    fileConfig(config.config_file_name, disable_existing_loggers=False)  # CLI runs only; tests keep their logging


def _restrict_app_role(connection: Connection) -> None:
    """The app reads the schema version (readiness gate) but must never change it."""
    connection.execute(
        text(
            """
            DO $$
            BEGIN
                IF EXISTS (SELECT FROM pg_roles WHERE rolname = 'peachclub_app') THEN
                    REVOKE INSERT, UPDATE, DELETE, TRUNCATE ON alembic_version FROM peachclub_app;
                END IF;
            END
            $$;
            """
        )
    )


def run_migrations(connection: Connection) -> None:
    connection.execute(text("SELECT pg_advisory_lock(:key)"), {"key": MIGRATION_LOCK_KEY})
    connection.execute(text(f"SET lock_timeout = '{DDL_LOCK_TIMEOUT}'"))
    connection.commit()  # a session-level advisory lock survives commits
    try:
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            compare_type=True,
            transaction_per_migration=True,
        )
        with context.begin_transaction():
            context.run_migrations()
        _restrict_app_role(connection)
        connection.commit()
    finally:
        connection.rollback()
        connection.execute(text("RESET lock_timeout"))
        connection.execute(text("SELECT pg_advisory_unlock(:key)"), {"key": MIGRATION_LOCK_KEY})
        connection.commit()


async def run_async() -> None:
    settings = get_settings()
    database = Database(migration_credentials(settings), settings, pool_size=1, max_overflow=0)
    try:
        async with database.engine.connect() as connection:
            await connection.run_sync(run_migrations)
    finally:
        await database.dispose()


if context.is_offline_mode():
    raise SystemExit("Offline (--sql) migrations are not supported; run against a database.")

provided = config.attributes.get("connection")
if provided is not None:
    run_migrations(provided)
else:
    asyncio.run(run_async())
