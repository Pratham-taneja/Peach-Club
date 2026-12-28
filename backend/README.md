# peachclub-api

PeachClub backend, Phase 1 (creator side): sign-up and login with Instagram or YouTube, handle claiming, lanes,
connected accounts and stats sync. Python 3.12, FastAPI, Postgres 16, Redis 7.

- Behaviour: [`../docs/PEACHCLUB_BACKEND_SPEC.md`](../docs/PEACHCLUB_BACKEND_SPEC.md)
- Plan, decisions, failsafes and review log: [`../docs/PLAN.md`](../docs/PLAN.md)
- What hosting must provide: [`../docs/hosting-requirements.md`](../docs/hosting-requirements.md)

**Status:** M1 (skeleton), M2 (database), M3 (security core), M4 (YouTube and Instagram connectors), M5 (sign-up, log-in,
connecting accounts, two-factor authentication) and M6 (background sync, stats, disconnecting and deleting) are done.
Next is M7: load test and clean-up.

## Run locally

Requires [uv](https://docs.astral.sh/uv/) and Docker.

The whole stack (Postgres, Redis, a one-off `migrate` step, then the API and the worker):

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
uv run uvicorn --factory app.main:create_app --reload --no-proxy-headers --no-access-log
```

- Liveness: <http://localhost:8000/api/v1/health>
- Readiness: <http://localhost:8000/api/v1/health/ready>
- API docs (not in production): <http://localhost:8000/api/v1/docs>

## Checks (all must pass before a milestone is done)

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy
TEST_DATABASE_ADMIN_URL=postgresql://postgres:postgres@localhost:5432/postgres \
TEST_REDIS_URL=redis://localhost:6379/15 uv run pytest
```

`TEST_DATABASE_ADMIN_URL` is the **compose** Postgres superuser: use your `POSTGRES_HOST_PORT`, and never point it
at a Postgres you use for anything else (it creates roles and resets their passwords). The tests create a
fresh `peachclub_test` database, apply the roles script and migrations, and test against the real thing. Without
the variable, database tests are skipped. The fixture refuses non-local hosts because it resets role passwords.
`TEST_REDIS_URL` works the same way for Redis tests; they flush the given database number, so use one nothing else
uses (15). To run `tests/unit` and `tests/integration` side by side, give each its own number.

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
- **Layout:** site on `peachclub.live` (Hostinger), API on `api.peachclub.live`: settings in
  [`../docs/hosting-requirements.md`](../docs/hosting-requirements.md) section 1. Production refuses combinations
  that would break login in browsers.

## Security core (M3)

- **Token encryption:** `app/core/crypto.py`. `app.state.cipher` is built at startup (`TOKEN_CIPHER=local` with
  `TOKEN_ENC_KEYS` in development, `kms` in production). Ciphertext is `v1:<key_id>:<base64>`; rotate by adding a
  key and switching `TOKEN_ENC_ACTIVE_KEY_ID`, keeping old keys for decryption.
- **Sessions:** `app/core/security.py` `SessionStore` (Redis stores only the SHA-256 of the token, 30-day sliding
  expiry). In routes, depend on `current_creator` (or `limit_creator_requests`, which adds the 120/min limit) from
  `app/modules/auth/deps.py`. Cookie-authenticated mutations need `X-PeachClub-Client: web` and a same-site Origin.
- **Rate limits:** `Depends(rate_limit_dependency("scope", limit=..., window_seconds=...))`, per IP by default.
  Redis outages fall back to per-process counters; the edge WAF is the overall cap.
- **OAuth state:** `sign_oauth_state` / `verify_oauth_state` (HMAC-SHA256 with `SECRET_KEY`, 10 minutes).

## Providers (M4)

`app.state.providers` maps each *configured* platform to its provider (`app/modules/social/providers/`). Providers
only call the platform and return plain data; services decide what to store.

- **Errors:** every failure is a `ProviderError`. Check `auth_error` (the creator must reconnect) and `transient`
  (try later); `kind` has the detail. `misconfigured` means *our* keys or project settings are wrong: alert, and
  never mark accounts as needing a reconnect. Errors and logs hold short codes only, never URLs, bodies or tokens.
- **Circuit breaker:** `app/core/circuit_breaker.py`, state in Redis (`pc:cb:*`), in memory while Redis is down.
  5 failures in a row within 60 s open it for 30 s, then one test call decides. Names: `instagram`, `youtube`,
  `youtube_analytics`, and `instagram_oauth` / `youtube_oauth` for tokens, so a used-up data quota can't block sign-in.
  Look for `circuit_opened` in the logs.
- **Settings:** a platform needs all three of its settings (id, secret, redirect URI). With only some of them it is off:
  development logs `platform_partly_configured`, production refuses to start. Production also requires https redirects.
- **Connections:** each platform has its own pool, so one that hangs can't slow the other.
- **Numbers:** `app/modules/social/metrics.py`, pure functions. Unknown is `None`, never 0. Shorts are a heuristic
  (180 seconds or less), because YouTube has no official flag.
- **Tests** use fake responses only (`tests/fixtures/`, respx); nothing calls the internet.

## Sign-in (M5)

Everything is explained in [`../docs/M5-DESIGN.md`](../docs/M5-DESIGN.md). In the code:

- `modules/auth/router.py`: the endpoints. `/auth/{platform}/start` and `/callback` are pages: errors redirect to the site.
- `modules/auth/oauth.py`: the flow itself. `accounts.py`: its database side. `two_factor.py`: 2FA.
- `core/cookies.py`: names and flags of our three cookies. `core/totp.py`: the 6-digit codes.

**A creator lost their phone and recovery codes.** First make sure it is really them (for example, a message from the
connected Instagram account). Then, as `peachclub_app`:

```sql
DELETE FROM creator_two_factor WHERE creator_id = (SELECT id FROM creators WHERE handle = 'their-handle');
```

They log in with Instagram or Google as before and can turn 2FA on again.

**Check a deployment** (also after changing DNS, the load balancer or the CDN):

```bash
uv run python scripts/smoke_test.py https://api.peachclub.live https://peachclub.live
```

## Syncing, leaving and deletion (M6)

Everything is explained in [`../docs/M6-DESIGN.md`](../docs/M6-DESIGN.md). In the code:

- `app/worker.py`: the background process (`uv run python -m app.worker`). It claims accounts and erases what is due.
- `modules/social/schedule.py`: claims, guarded writes, YouTube quota. `sync.py`: one sync. `service.py`: what creators see.
- `modules/social/removal.py`: everything that erases. `modules/auth/leaving.py`: disconnect and delete.
- `modules/webhooks/`: Meta's two requests.

**A creator deleted their account and wants it back** (possible for 6 days). Make sure it is really them, then as
`peachclub_app`:

```sql
BEGIN;
UPDATE social_accounts a SET status = 'needs_reconnect' FROM creators c
  WHERE c.id = a.creator_id AND c.handle = 'their-handle' AND c.status = 'deleted'
    AND a.status = 'revoked' AND a.delete_after = c.delete_after;  -- not the ones disconnected before
UPDATE creators SET status = 'active', delete_after = NULL WHERE handle = 'their-handle' AND status = 'deleted';
COMMIT;
```

They log in with Instagram or Google as before, which also saves their numbers from being erased.

**Meta deletion requests we can't match** (log `meta_request_unmatched`): Meta sent an id we don't have stored.

```sql
SELECT code, kind, person_id, created_at FROM deletion_requests WHERE completed_at IS NULL AND social_account_id IS NULL;
```

Find out whose it is (ask through the app's Meta contact, or look for recent `needs_reconnect` Instagram accounts). Then
let the next purge, within the hour, erase what was asked for, or close the request if it isn't one of ours. The status
depends on `kind`: `'revoked'` for `deletion` (the account goes), `'needs_reconnect'` for `deauthorize` (only its data goes,
the creator can still log in):

```sql
BEGIN;
UPDATE social_accounts SET status = '<revoked or needs_reconnect>', access_token_enc = NULL, refresh_token_enc = NULL, token_expires_at = NULL,
  sync_attempt_id = NULL, sync_lease_until = NULL, delete_after = now() WHERE id = '<account id>';
UPDATE deletion_requests SET social_account_id = '<account id>', person_id = NULL WHERE code = '<code>';
COMMIT;

UPDATE deletion_requests SET completed_at = now(), person_id = NULL WHERE code = '<code>';  -- not one of ours
```

## What creators tell about themselves (M8)

Explained in [`../docs/M8-DESIGN.md`](../docs/M8-DESIGN.md). In the code: `modules/creators/profile_rules.py` (what may be
written), `places.py` (one name per city), `service.py` (saving). The page's lists of cities and languages have to match
these; a test compares them. The text next to "Let brands find me" has a version, `DISCOVERY_NOTICE`: change both together.

**Checking past brand work.** Nobody but us can mark an entry as checked. Look at the oldest ones, as `peachclub_app`:

```sql
SELECT w.id, c.handle, w.brand, w.year, w.url FROM brand_work w JOIN creators c ON c.id = w.creator_id
  WHERE w.checked_at IS NULL AND c.status = 'active' ORDER BY w.updated_at LIMIT 20;
```

Open the link. Is the post on the creator's own connected account, does it show the brand, does the year fit? Then mark it,
with the values you looked at. `UPDATE 0` means the creator changed it meanwhile: look again.

```sql
UPDATE brand_work SET checked_at = now() WHERE id = <id> AND brand = '<brand>' AND year = <year> AND url = '<url>';
```

Leave the ones you aren't sure about: they stay "Not checked yet". A creator's own change takes the mark away again.

## Layout

```
app/
  main.py            create_app(): middleware, routers, exception handlers, database wiring
  core/              config, errors, logging, middleware, flags (kill switches), circuit breaker, health registry
  worker.py          the background process: syncs and erasing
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
- **Readiness:** dependencies register a check on `app.state.readiness` (today: `database`, `schema`, `redis`);
  the endpoint returns 503 if any fails. The container health check uses liveness, so a database blip never
  restarts containers.

## Database CA bundle (production)

`DB_SSL_MODE=verify-full` needs the RDS CA bundle. Download it into `certs/` before building the image:

```bash
curl -fsSL -o certs/rds-global-bundle.pem https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem
```

Set `DB_SSL_ROOT_CERT=/app/certs/rds-global-bundle.pem`.
