"""Real-Postgres test database (spec section 2: tests run against real Postgres).

Set ``TEST_DATABASE_ADMIN_URL`` to a superuser URL of a **local or CI** Postgres, for example the compose one:

    TEST_DATABASE_ADMIN_URL=postgresql://postgres:postgres@localhost:5433/postgres uv run pytest

Once per test run this drops and recreates ``peachclub_test``, runs ``scripts/db_roles.sql`` (setting both role
passwords to ``dev``), and migrates it as ``peachclub_migrator``. Because it resets role passwords, it refuses any
host that isn't local or the CI/compose service. Without the variable, database tests are skipped.
"""

from __future__ import annotations

import asyncio
import os
from dataclasses import dataclass
from pathlib import Path

import asyncpg
import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import Connection
from sqlalchemy.engine import URL, make_url
from sqlalchemy.ext.asyncio import create_async_engine

BACKEND_DIR = Path(__file__).resolve().parents[1]
TEST_DB_NAME = os.environ.get("TEST_DB_NAME", "peachclub_test")  # another one per run lets two runs share a server
ROLE_PASSWORD = "dev"
_SAFE_HOSTS = {"localhost", "127.0.0.1", "::1", "postgres"}


@dataclass(frozen=True)
class DatabaseUrls:
    admin: URL  # superuser, connected to the test database
    migrator: URL
    app: URL

    @staticmethod
    def asyncpg_dsn(url: URL) -> str:
        return url.set(drivername="postgresql").render_as_string(hide_password=False)


def alembic_config() -> Config:
    return Config(str(BACKEND_DIR / "alembic.ini"))


def run_upgrade(connection: Connection, revision: str = "head") -> None:
    config = alembic_config()
    config.attributes["connection"] = connection
    command.upgrade(config, revision)


async def migrate(url: URL) -> None:
    engine = create_async_engine(url)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_upgrade)
    finally:
        await engine.dispose()


async def _prepare(admin_server: URL, database: DatabaseUrls) -> None:
    server = await asyncpg.connect(DatabaseUrls.asyncpg_dsn(admin_server))
    try:
        await server.execute("SELECT pg_advisory_lock(6)")  # roles belong to the server: runs prepare one by one
        await server.execute(f'DROP DATABASE IF EXISTS "{TEST_DB_NAME}" WITH (FORCE)')
        await server.execute(f'CREATE DATABASE "{TEST_DB_NAME}"')
        admin = await asyncpg.connect(DatabaseUrls.asyncpg_dsn(database.admin))
        try:
            await admin.execute((BACKEND_DIR / "scripts" / "db_roles.sql").read_text())
            for role in ("peachclub_migrator", "peachclub_app"):
                await admin.execute(f"ALTER ROLE {role} PASSWORD '{ROLE_PASSWORD}'")
        finally:
            await admin.close()
    finally:
        await server.close()
    await migrate(database.migrator)


@pytest.fixture(scope="session")
def test_database() -> DatabaseUrls:
    raw = os.environ.get("TEST_DATABASE_ADMIN_URL")
    if not raw:
        pytest.skip("TEST_DATABASE_ADMIN_URL is not set (see tests/db.py)")
    admin_server = make_url(raw).set(drivername="postgresql+asyncpg")
    if admin_server.host not in _SAFE_HOSTS:
        pytest.fail(f"Refusing to reset role passwords on non-local host {admin_server.host!r}.")
    on_test_db = admin_server.set(database=TEST_DB_NAME)
    database = DatabaseUrls(
        admin=on_test_db,
        migrator=on_test_db.set(username="peachclub_migrator", password=ROLE_PASSWORD),
        app=on_test_db.set(username="peachclub_app", password=ROLE_PASSWORD),
    )
    asyncio.run(_prepare(admin_server, database))
    return database
