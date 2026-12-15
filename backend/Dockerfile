# syntax=docker/dockerfile:1.7
# Multi-stage build: dependencies are resolved with uv in a builder image; the runtime image has no build tools
# and runs as a non-root user.

FROM python:3.12-slim AS builder
COPY --from=ghcr.io/astral-sh/uv:0.12 /uv /usr/local/bin/uv
ENV UV_COMPILE_BYTECODE=1 UV_LINK_MODE=copy UV_PYTHON_DOWNLOADS=never
WORKDIR /app
COPY pyproject.toml uv.lock ./
RUN --mount=type=cache,target=/root/.cache/uv uv sync --frozen --no-dev --no-install-project
COPY app ./app
COPY migrations ./migrations
COPY alembic.ini ./

FROM python:3.12-slim AS runtime
RUN groupadd --system --gid 10001 app && useradd --system --uid 10001 --gid app --no-create-home app
WORKDIR /app
ENV PATH="/app/.venv/bin:$PATH" PYTHONDONTWRITEBYTECODE=1 PYTHONUNBUFFERED=1
COPY --from=builder --chown=app:app /app /app
# RDS CA bundle for DB_SSL_MODE=verify-full (see README). The glob keeps the build working when certs/ is empty.
COPY --chown=app:app certs* /app/certs/
USER app
EXPOSE 8000
# Container health = liveness (/health), on purpose: an orchestrator restarts containers that fail this check, and
# restarting every instance because Postgres or Redis is briefly down would turn a blip into an outage.
# Traffic routing uses readiness (/health/ready) at the load balancer instead (docs/hosting-requirements.md).
HEALTHCHECK --interval=10s --timeout=3s --start-period=10s --retries=3 \
  CMD ["python", "-c", "import urllib.request,sys; sys.exit(0 if urllib.request.urlopen('http://127.0.0.1:8000/api/v1/health', timeout=2).status == 200 else 1)"]
# --no-access-log: uvicorn's access log prints full URLs (OAuth codes in query strings). The app logs requests itself.
# --no-proxy-headers: forwarded headers are handled inside the app, trusting only FORWARDED_ALLOW_IPS (validated).
CMD ["uvicorn", "--factory", "app.main:create_app", "--host", "0.0.0.0", "--port", "8000", \
     "--no-access-log", "--no-proxy-headers", "--loop", "uvloop", "--http", "httptools"]
