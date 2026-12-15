# peachclub-api

PeachClub backend, Phase 1 (creator side): sign-up and login with Instagram or YouTube, handle claiming, lanes,
connected accounts and stats sync. Python 3.12, FastAPI, Postgres 16, Redis 7.

- Behaviour: [`../docs/PEACHCLUB_BACKEND_SPEC.md`](../docs/PEACHCLUB_BACKEND_SPEC.md)
- Plan, decisions, failsafes and review log: [`../docs/PLAN.md`](../docs/PLAN.md)
- What hosting must provide: [`../docs/hosting-requirements.md`](../docs/hosting-requirements.md)

**Status:** M1 (skeleton) and M2 (database) are done: config, error format, redacting logs, security middleware,
health and readiness probes, `GET /api/v1/auth/providers`, the Postgres schema with migrations, least-privilege
roles and kill switches stored in the database. Sessions, providers and OAuth arrive in M3–M6.

## Run locally

Requires [uv](https://docs.astral.sh/uv/) and Docker.

The whole stack (Postgres, Redis, a one-off `migrate` step, then the API):

```bash
cp .env.example .env          # then set SECRET_KEY (command in the file)
docker compose up --build
```

The first start of the Postgres volume creates the `peachclub_migrator` and `peachclub_app` roles (password `dev`,
local only) from `scripts/db_roles.sql`.

To run the API on your machine instead, keep Postgres and Redis in Docker and point `DATABASE_URL` /
`MIGRATION_DATABASE_URL` at `POSTGRES_HOST_PORT`:

```bash
docker compose up -d postgres redis
uv sync
uv run alembic upgrade head
uv run uvicorn --factory app.main:create_app --reload --no-proxy-headers
```

- Liveness: <http://localhost:8000/api/v1/health>
- Readiness: <http://localhost:8000/api/v1/health/ready>
- API docs (not in production): <http://localhost:8000/api/v1/docs>

## Checks (all must pass before a milestone is done)

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy
TEST_DATABASE_ADMIN_URL=postgresql://postgres:postgres@localhost:5432/postgres uv run pytest
```

`TEST_DATABASE_ADMIN_URL` is the **compose** Postgres superuser: use your `POSTGRES_HOST_PORT`, and never point it
at a Postgres you use for anything else (it creates roles and resets their passwords). The tests create a
fresh `peachclub_test` database, apply the roles script and migrations, and test against the real thing. Without
the variable, database tests are skipped. The fixture refuses non-local hosts because it resets role passwords.

CI (`../.github/workflows/backend.yml`) runs all of it, plus `pip-audit` and a Docker image build.

## Database

- **Migrations:** `uv run alembic upgrade head` (uses `MIGRATION_DATABASE_URL` / `MIGRATION_DB_SECRET_ARN`).
  New migration: `uv run alembic revision -m "what changes"`, then write it by hand. Migrations are
  **expand-only** (plan F6): add tables, nullable or defaulted columns, and indexes. Never drop or rename something
  the previous release still uses, and never edit a migration that has run anywhere shared. A test fails if the
  models and the migrations disagree.
- **Roles:** `scripts/db_roles.sql` (run once per database as the admin user). The API and worker use
  `peachclub_app` (DML only); only migrations use `peachclub_migrator`.
- **Sessions:** depend on `app.db.session.get_session` in routers and pass the session to services. Services commit.
- **Outages:** database failures become `503 service_unavailable` with `Retry-After`, never a 500.
- **AWS:** [`../docs/aws-checklist.md`](../docs/aws-checklist.md).

## Layout

```
app/
  main.py            create_app(): middleware, routers, exception handlers, database wiring
  core/              config, errors, logging, middleware, flags (kill switches), health registry
  db/                declarative base, engine/sessions, credential sources, schema-version gate, model registry
  modules/<name>/    router.py (HTTP) -> service.py (logic) -> schemas.py / models.py
migrations/          Alembic (async, advisory-locked)
scripts/             db_roles.sql; dev/ holds local-only helpers
tests/unit           pure logic
tests/integration    HTTP-level behaviour and real-Postgres tests (tests/db.py)
```

## Conventions worth knowing

- **Errors:** raise `AppError(ErrorCode.X, "message", status)` from services. Every error response is
  `{"error": {"code", "message", "details"}}`. Codes are an enum in `app/core/errors.py` and appear in OpenAPI.
- **Logging:** use `structlog.get_logger(__name__)`. Sensitive keys and URL query strings are redacted
  automatically, but don't rely on it: never pass tokens or full provider URLs.
- **Kill switches:** `GET /api/v1/auth/providers` reports which platforms are usable. Flip a row in the
  `feature_flags` table to pause sign-ups, a platform, or syncing (SQL in `../docs/aws-checklist.md`); every
  process picks it up within 15 s. If the table can't be read on a cold start, sign-ups fail closed.
- **Readiness:** dependencies register a check on `app.state.readiness` (today: `database`, `schema`); the
  endpoint returns 503 if any fails. The container health check uses liveness, so a database blip never
  restarts containers.

## Database CA bundle (production)

`DB_SSL_MODE=verify-full` needs the RDS CA bundle. Download it into `certs/` before building the image:

```bash
curl -fsSL -o certs/rds-global-bundle.pem https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem
```

Set `DB_SSL_ROOT_CERT=/app/certs/rds-global-bundle.pem`.
