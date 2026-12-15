-- PeachClub database roles (spec section 8.2). Run once per database as the admin / master user, for example:
--
--   psql "postgresql://<admin>@<host>:5432/peachclub" -f scripts/db_roles.sql
--
-- Safe to run again: every step is idempotent. It creates no passwords. Set them afterwards and store each in its
-- own Secrets Manager secret (docs/aws-checklist.md):
--
--   ALTER ROLE peachclub_migrator PASSWORD '...';
--   ALTER ROLE peachclub_app PASSWORD '...';
--
-- peachclub_migrator  DDL: owns every table. Used only by the one-off migrate task (Alembic).
-- peachclub_app       DML only (SELECT/INSERT/UPDATE/DELETE). Used by the API and the worker.
--                     The migrations narrow it further: read-only on feature_flags and alembic_version, no UPDATE
--                     on the append-only stats tables.

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'peachclub_migrator') THEN
        CREATE ROLE peachclub_migrator LOGIN;
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname = 'peachclub_app') THEN
        CREATE ROLE peachclub_app LOGIN;
    END IF;
END
$$;

-- Server-side limits for the app role. Set on the role (not per connection) so they hold behind RDS Proxy too.
-- A runaway query or a forgotten open transaction can't hold connections or locks for long under load.
ALTER ROLE peachclub_app SET statement_timeout = '5s';
ALTER ROLE peachclub_app SET idle_in_transaction_session_timeout = '15s';

-- Extensions the schema needs (both are "trusted", but creating them here avoids depending on that).
CREATE EXTENSION IF NOT EXISTS pgcrypto;
CREATE EXTENSION IF NOT EXISTS citext;

-- Nobody else may create objects in the public schema (already the default on Postgres 15+).
REVOKE CREATE ON SCHEMA public FROM PUBLIC;

DO $$
BEGIN
    EXECUTE format('GRANT CONNECT ON DATABASE %I TO peachclub_migrator, peachclub_app', current_database());
END
$$;

GRANT USAGE, CREATE ON SCHEMA public TO peachclub_migrator;
GRANT USAGE ON SCHEMA public TO peachclub_app;

-- Tables and sequences the migrator creates later are usable by the app role automatically.
ALTER DEFAULT PRIVILEGES FOR ROLE peachclub_migrator IN SCHEMA public
    GRANT SELECT, INSERT, UPDATE, DELETE ON TABLES TO peachclub_app;
ALTER DEFAULT PRIVILEGES FOR ROLE peachclub_migrator IN SCHEMA public
    GRANT USAGE, SELECT ON SEQUENCES TO peachclub_app;
