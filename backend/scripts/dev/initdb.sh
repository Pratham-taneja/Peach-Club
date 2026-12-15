#!/bin/sh
# Local development only: runs once when the compose Postgres volume is first created.
# Creates the two roles with the throwaway password "dev" (matches .env.example). Never use this in AWS.
set -eu
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" -f /scripts/db_roles.sql
psql -v ON_ERROR_STOP=1 --username "$POSTGRES_USER" --dbname "$POSTGRES_DB" <<'SQL'
ALTER ROLE peachclub_migrator PASSWORD 'dev';
ALTER ROLE peachclub_app PASSWORD 'dev';
SQL
