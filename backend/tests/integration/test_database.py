"""M2 against a real Postgres: migration, roles and privileges, constraints, kill switches, schema gate, app wiring.

Skipped unless TEST_DATABASE_ADMIN_URL is set (see tests/db.py).
"""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator

import asyncpg
import pytest
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from fastapi.testclient import TestClient
from pydantic import SecretStr
from sqlalchemy import Connection, text
from sqlalchemy.engine import URL
from sqlalchemy.ext.asyncio import create_async_engine

from app.core.flags import DbFlagSource, FeatureFlags
from app.db.credentials import UrlCredentials
from app.db.models import Base
from app.db.schema import SchemaBehindError, SchemaGate
from app.db.session import Database
from app.main import create_app
from tests.conftest import make_settings
from tests.db import DatabaseUrls, run_upgrade

MIGRATION_LOCK_KEY = 0x5045_4143_4801  # same constant as migrations/env.py
DEFAULTS = FeatureFlags(signups_enabled=True, instagram_enabled=True, youtube_enabled=True, sync_enabled=True)


async def _connect(url: URL) -> asyncpg.Connection:
    return await asyncpg.connect(DatabaseUrls.asyncpg_dsn(url))


@pytest.fixture
async def admin(test_database: DatabaseUrls) -> AsyncIterator[asyncpg.Connection]:
    connection = await _connect(test_database.admin)
    try:
        yield connection
    finally:
        await connection.close()


@pytest.fixture
async def app_conn(test_database: DatabaseUrls) -> AsyncIterator[asyncpg.Connection]:
    connection = await _connect(test_database.app)
    try:
        yield connection
    finally:
        await connection.close()


def _database(url: URL, **overrides: object) -> Database:
    return Database(UrlCredentials(SecretStr(DatabaseUrls.asyncpg_dsn(url))), make_settings(**overrides))


# --- Migration ----------------------------------------------------------------------------------------------------


async def test_migration_matches_the_orm_models(test_database: DatabaseUrls) -> None:
    def diff(connection: Connection) -> list[object]:
        context = MigrationContext.configure(connection, opts={"compare_type": True})
        return list(compare_metadata(context, Base.metadata))

    engine = create_async_engine(test_database.migrator)
    try:
        async with engine.connect() as connection:
            assert await connection.run_sync(diff) == []
    finally:
        await engine.dispose()


async def test_constraint_and_index_names_match_the_models(admin: asyncpg.Connection) -> None:
    """compare_metadata ignores check-constraint names; later migrations will refer to them, so pin them."""
    expected = set()
    for table in Base.metadata.tables.values():
        expected |= {str(c.name) for c in table.constraints if c.name}
        expected |= {str(i.name) for i in table.indexes}
    rows = await admin.fetch(
        "SELECT conname AS name FROM pg_constraint c JOIN pg_namespace n ON n.oid = c.connamespace "
        "WHERE n.nspname = 'public' AND conrelid <> 'alembic_version'::regclass "
        "UNION SELECT indexname FROM pg_indexes WHERE schemaname = 'public' AND tablename <> 'alembic_version'"
    )
    assert {row["name"] for row in rows} == expected


async def test_concurrent_migrate_waits_for_the_advisory_lock(
    test_database: DatabaseUrls, admin: asyncpg.Connection
) -> None:
    await admin.execute("SELECT pg_advisory_lock($1)", MIGRATION_LOCK_KEY)
    engine = create_async_engine(test_database.migrator)
    try:
        async with engine.connect() as connection:
            upgrade = asyncio.create_task(connection.run_sync(run_upgrade))
            await asyncio.sleep(0.5)
            assert not upgrade.done(), "a second migrate must wait while another holds the lock"
            await admin.execute("SELECT pg_advisory_unlock($1)", MIGRATION_LOCK_KEY)
            await asyncio.wait_for(upgrade, 10)  # then proceeds; already at head, so it changes nothing
    finally:
        await engine.dispose()
    assert await admin.fetchval("SELECT version_num FROM alembic_version") == "0002"


# --- Roles and privileges (spec 8.2) -----------------------------------------------------------------------------


async def test_app_role_has_server_side_timeouts(app_conn: asyncpg.Connection) -> None:
    assert await app_conn.fetchval("SHOW statement_timeout") == "5s"
    assert await app_conn.fetchval("SHOW idle_in_transaction_session_timeout") == "15s"


@pytest.mark.parametrize(
    "statement",
    [
        "CREATE TABLE sneaky (id int)",
        "DROP TABLE creators",
        "UPDATE feature_flags SET enabled = false",
        "DELETE FROM feature_flags",
        "UPDATE alembic_version SET version_num = 'x'",
        "UPDATE metric_snapshots SET followers = 1",
        "UPDATE audience_demographics SET data = '[]'",
        "TRUNCATE creators",
    ],
)
async def test_app_role_cannot_change_schema_flags_or_history(app_conn: asyncpg.Connection, statement: str) -> None:
    with pytest.raises(asyncpg.InsufficientPrivilegeError):
        await app_conn.execute(statement)


async def test_app_role_can_read_flags_and_schema_version(app_conn: asyncpg.Connection) -> None:
    assert await app_conn.fetchval("SELECT count(*) FROM feature_flags") == 4
    assert await app_conn.fetchval("SELECT version_num FROM alembic_version") == "0002"


# --- Constraints and cascades ------------------------------------------------------------------------------------


async def _new_creator(conn: asyncpg.Connection, handle: str | None = None) -> uuid.UUID:
    handle = handle or f"c-{uuid.uuid4().hex[:12]}"
    creator_id: uuid.UUID = await conn.fetchval(
        "INSERT INTO creators (handle, lanes) VALUES ($1, $2) RETURNING id", handle, ["beauty"]
    )
    return creator_id


async def _new_account(
    conn: asyncpg.Connection, creator_id: uuid.UUID, platform_user_id: str | None = None
) -> uuid.UUID:
    account_id: uuid.UUID = await conn.fetchval(
        "INSERT INTO social_accounts (creator_id, platform, platform_user_id, access_token_enc) "
        "VALUES ($1, 'instagram', $2, 'v1:k1:ciphertext') RETURNING id",
        creator_id,
        platform_user_id or uuid.uuid4().hex,
    )
    return account_id


@pytest.mark.parametrize(
    ("handle", "lanes"),
    [
        ("Upper-Case", ["beauty"]),  # must be stored lowercase
        ("-starts-with-hyphen", ["beauty"]),
        ("ab", ["beauty"]),  # too short
        ("fine-handle", ["a", "b", "c", "d"]),  # more than 3 lanes
    ],
)
async def test_creator_constraints(app_conn: asyncpg.Connection, handle: str, lanes: list[str]) -> None:
    with pytest.raises(asyncpg.CheckViolationError):
        await app_conn.execute("INSERT INTO creators (handle, lanes) VALUES ($1, $2)", handle, lanes)


async def test_handle_is_unique_and_looked_up_case_insensitively(app_conn: asyncpg.Connection) -> None:
    await _new_creator(app_conn, "taken-handle")
    assert await app_conn.fetchval("SELECT count(*) FROM creators WHERE handle = 'TAKEN-Handle'") == 1
    with pytest.raises(asyncpg.UniqueViolationError):
        await _new_creator(app_conn, "taken-handle")


async def test_same_platform_account_cannot_be_claimed_twice(app_conn: asyncpg.Connection) -> None:
    first, second = await _new_creator(app_conn), await _new_creator(app_conn)
    await _new_account(app_conn, first, "ig-123")
    with pytest.raises(asyncpg.UniqueViolationError):
        await _new_account(app_conn, second, "ig-123")


async def test_new_accounts_are_due_for_sync_immediately(app_conn: asyncpg.Connection) -> None:
    account_id = await _new_account(app_conn, await _new_creator(app_conn))
    row = await app_conn.fetchrow(
        "SELECT next_sync_at <= now() AS due, sync_lease_until, sync_attempt_id, status FROM social_accounts "
        "WHERE id = $1",
        account_id,
    )
    assert row is not None
    assert dict(row) == {"due": True, "sync_lease_until": None, "sync_attempt_id": None, "status": "active"}


async def test_deleting_a_creator_cascades_as_the_app_role(app_conn: asyncpg.Connection) -> None:
    creator_id = await _new_creator(app_conn)
    account_id = await _new_account(app_conn, creator_id)
    await app_conn.execute("INSERT INTO metric_snapshots (social_account_id, sample_size) VALUES ($1, 0)", account_id)
    await app_conn.execute(
        "INSERT INTO audience_demographics (social_account_id, audience, dimension, data) "
        "VALUES ($1, 'followers', 'age', '[]')",
        account_id,
    )
    await app_conn.execute("DELETE FROM creators WHERE id = $1", creator_id)
    assert await app_conn.fetchval("SELECT count(*) FROM social_accounts WHERE id = $1", account_id) == 0
    assert (
        await app_conn.fetchval("SELECT count(*) FROM metric_snapshots WHERE social_account_id = $1", account_id) == 0
    )


async def test_concurrent_quota_reservations_never_exceed_the_limit(
    test_database: DatabaseUrls, app_conn: asyncpg.Connection
) -> None:
    """The plan 5.1 reservation statement, raced from 10 connections: exactly 3 of 10 fit in a 10-unit budget."""
    bucket = uuid.uuid4().hex
    await app_conn.execute(
        "INSERT INTO provider_quota_usage (provider, bucket, quota_day) VALUES ('youtube', $1, current_date)", bucket
    )
    reserve = (
        "UPDATE provider_quota_usage SET units_used = units_used + $2 "
        "WHERE provider = 'youtube' AND bucket = $1 AND quota_day = current_date AND units_used + $2 <= $3 "
        "RETURNING units_used"
    )
    pool = await asyncpg.create_pool(DatabaseUrls.asyncpg_dsn(test_database.app), min_size=10, max_size=10)
    try:
        results = await asyncio.gather(*(pool.fetchval(reserve, bucket, 3, 10) for _ in range(10)))
    finally:
        await pool.close()
    assert sorted(r for r in results if r is not None) == [3, 6, 9]
    assert await app_conn.fetchval("SELECT units_used FROM provider_quota_usage WHERE bucket = $1", bucket) == 9


# --- Kill switches from the database (F3) ------------------------------------------------------------------------


async def test_db_flags_follow_the_table_after_the_cache_expires(
    test_database: DatabaseUrls, admin: asyncpg.Connection
) -> None:
    now = [0.0]
    database = _database(test_database.app)
    source = DbFlagSource(database.sessionmaker, DEFAULTS, clock=lambda: now[0])
    try:
        assert (await source.get()).instagram_enabled is True
        await admin.execute("UPDATE feature_flags SET enabled = false WHERE name = 'instagram_enabled'")
        assert (await source.get()).instagram_enabled is True  # still cached
        now[0] = 16.0
        assert (await source.get()).instagram_enabled is False
    finally:
        await admin.execute("UPDATE feature_flags SET enabled = true WHERE name = 'instagram_enabled'")
        await database.dispose()


async def test_db_flags_missing_row_uses_the_settings_default(
    test_database: DatabaseUrls, admin: asyncpg.Connection
) -> None:
    database = _database(test_database.app)
    defaults = FeatureFlags(signups_enabled=True, instagram_enabled=True, youtube_enabled=True, sync_enabled=False)
    async with admin.transaction():
        await admin.execute("DELETE FROM feature_flags WHERE name = 'sync_enabled'")
    try:
        assert (await DbFlagSource(database.sessionmaker, defaults).get()).sync_enabled is False
    finally:
        await admin.execute("INSERT INTO feature_flags (name, enabled) VALUES ('sync_enabled', true)")
        await database.dispose()


async def test_db_flags_fail_closed_when_the_database_is_down() -> None:
    database = Database(UrlCredentials(_closed_port_url()), make_settings(db_connect_timeout_seconds=1))
    try:
        assert await DbFlagSource(database.sessionmaker, DEFAULTS).get() == FeatureFlags.all_closed()
    finally:
        await database.dispose()


# --- Schema gate (F6) --------------------------------------------------------------------------------------------


async def test_schema_gate_passes_at_head_and_for_newer_unknown_revisions(
    test_database: DatabaseUrls, admin: asyncpg.Connection
) -> None:
    database = _database(test_database.app)
    try:
        await SchemaGate(database).check()
        await admin.execute("UPDATE alembic_version SET version_num = 'from-a-newer-release'")
        await SchemaGate(database).check()
    finally:
        await admin.execute("UPDATE alembic_version SET version_num = '0002'")
        await database.dispose()


async def test_schema_gate_fails_on_an_unmigrated_database(
    test_database: DatabaseUrls, admin: asyncpg.Connection
) -> None:
    database = _database(test_database.app)
    await admin.execute("DELETE FROM alembic_version")
    try:
        with pytest.raises(SchemaBehindError):
            await SchemaGate(database).check()
    finally:
        await admin.execute("INSERT INTO alembic_version (version_num) VALUES ('0002')")
        await database.dispose()


# --- The app, wired to the database ------------------------------------------------------------------------------


def test_readiness_checks_database_and_schema(test_database: DatabaseUrls) -> None:
    settings = make_settings(database_url=DatabaseUrls.asyncpg_dsn(test_database.app))
    with TestClient(create_app(settings)) as client:
        response = client.get("/api/v1/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"database": True, "schema": True}}


def test_providers_endpoint_reads_kill_switches_from_the_database(test_database: DatabaseUrls) -> None:
    async def set_signups(enabled: bool) -> None:
        connection = await _connect(test_database.admin)
        try:
            await connection.execute("UPDATE feature_flags SET enabled = $1 WHERE name = 'signups_enabled'", enabled)
        finally:
            await connection.close()

    asyncio.run(set_signups(False))
    try:
        settings = make_settings(database_url=DatabaseUrls.asyncpg_dsn(test_database.app))
        with TestClient(create_app(settings)) as client:
            assert client.get("/api/v1/auth/providers").json()["signups_enabled"] is False
    finally:
        asyncio.run(set_signups(True))


def test_database_down_means_not_ready_and_signups_closed() -> None:
    settings = make_settings(database_url=_closed_port_url().get_secret_value(), db_connect_timeout_seconds=1)
    with TestClient(create_app(settings)) as client:
        ready = client.get("/api/v1/health/ready")
        providers = client.get("/api/v1/auth/providers")
    assert ready.status_code == 503
    assert ready.json()["checks"] == {"database": False, "schema": False}
    assert providers.status_code == 200
    assert providers.json()["signups_enabled"] is False


def _closed_port_url() -> SecretStr:
    # Port 1 on localhost: nothing listens there, so connecting fails immediately.
    return SecretStr("postgresql://peachclub_app:x@127.0.0.1:1/peachclub")


async def test_database_ping(test_database: DatabaseUrls) -> None:
    database = _database(test_database.app)
    try:
        await database.ping()
        async with database.sessionmaker() as session:
            assert (await session.execute(text("SELECT current_user"))).scalar_one() == "peachclub_app"
    finally:
        await database.dispose()
