# peachclub-api

PeachClub backend, Phase 1 (creator side): sign-up and login with Instagram or YouTube, handle claiming, lanes,
connected accounts and stats sync. Python 3.12, FastAPI, Postgres 16, Redis 7.

- Behaviour: [`../docs/PEACHCLUB_BACKEND_SPEC.md`](../docs/PEACHCLUB_BACKEND_SPEC.md)
- Plan, decisions, failsafes and review log: [`../docs/PLAN.md`](../docs/PLAN.md)
- What hosting must provide: [`../docs/hosting-requirements.md`](../docs/hosting-requirements.md)

**Status:** milestone M1 (skeleton): config, error format, logging with redaction, security middleware, health
probes, `GET /api/v1/auth/providers`. Database, sessions and OAuth arrive in M2–M6.

## Run locally

Requires [uv](https://docs.astral.sh/uv/) and Docker.

```bash
cp .env.example .env          # then set SECRET_KEY (command in the file)
uv sync
uv run uvicorn --factory app.main:create_app --reload --no-proxy-headers
```

Or the whole stack (API, Postgres, Redis):

```bash
docker compose up --build
```

- Liveness: <http://localhost:8000/api/v1/health>
- Readiness: <http://localhost:8000/api/v1/health/ready>
- API docs (not in production): <http://localhost:8000/api/v1/docs>

## Checks (all must pass before a milestone is done)

```bash
uv run ruff check . && uv run ruff format --check .
uv run mypy
uv run pytest
```

CI (`../.github/workflows/backend.yml`) also runs `pip-audit` and builds the Docker image.

## Layout

```
app/
  main.py            create_app(): middleware, routers, exception handlers
  core/              config, errors, logging, middleware, flags (kill switches), health registry
  modules/<name>/    router.py (HTTP) -> service.py (logic) -> schemas.py / models.py
tests/unit           pure logic
tests/integration    HTTP-level behaviour
```

## Conventions worth knowing

- **Errors:** raise `AppError(ErrorCode.X, "message", status)` from services. Every error response is
  `{"error": {"code", "message", "details"}}`. Codes are an enum in `app/core/errors.py` and appear in OpenAPI.
- **Logging:** use `structlog.get_logger(__name__)`. Sensitive keys and URL query strings are redacted
  automatically, but don't rely on it: never pass tokens or full provider URLs.
- **Kill switches:** `GET /api/v1/auth/providers` reports which platforms are usable. Flip `FLAG_*` settings
  (M2: the `feature_flags` table) to pause sign-ups, a platform, or syncing.
- **Readiness:** dependencies register a check on `app.state.readiness`; the endpoint returns 503 if any fails.

## Database CA bundle (production)

`DB_SSL_MODE=verify-full` needs the RDS CA bundle. Download it into `certs/` before building the image:

```bash
curl -fsSL -o certs/rds-global-bundle.pem https://truststore.pki.rds.amazonaws.com/global/global-bundle.pem
```

Set `DB_SSL_ROOT_CERT=/app/certs/rds-global-bundle.pem`.
