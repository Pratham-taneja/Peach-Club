"""Application factory.

``create_app()`` wires configuration, logging, middleware, exception handlers and routers. Tests call it with
their own :class:`Settings`; production runs ``uvicorn --factory app.main:create_app`` (see the Dockerfile).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from uvicorn.middleware.proxy_headers import ProxyHeadersMiddleware

from app.core.circuit_breaker import CircuitBreakers
from app.core.config import Settings, get_settings
from app.core.crypto import build_token_cipher
from app.core.errors import UnhandledErrorMiddleware, register_exception_handlers
from app.core.flags import DbFlagSource, FeatureFlags, FlagSource, SettingsFlagSource
from app.core.health import ReadinessRegistry
from app.core.logging import configure_logging
from app.core.middleware import (
    HostCheckMiddleware,
    RequestLogMiddleware,
    SecurityHeaders,
    SecurityHeadersMiddleware,
)
from app.core.rate_limit import RateLimiter
from app.core.redis import RedisCircuit, check_redis_readiness, create_redis_client
from app.core.security import SessionStore
from app.db.schema import SchemaGate
from app.db.session import Database, app_credentials
from app.modules.auth.router import leaving_router, two_factor_router
from app.modules.auth.router import router as auth_router
from app.modules.creators.router import router as creators_router
from app.modules.health.router import router as health_router
from app.modules.social.providers import open_providers
from app.modules.social.router import router as social_router
from app.modules.webhooks.router import router as webhooks_router

API_PREFIX = "/api/v1"


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, json=not settings.is_development)

    # Built eagerly but connects lazily: the first query opens the pool, so startup never waits on the database.
    credentials = app_credentials(settings)
    database = Database(credentials, settings) if credentials is not None else None
    readiness = ReadinessRegistry()
    flags: FlagSource
    if database is not None:
        flags = DbFlagSource(database.sessionmaker, defaults=FeatureFlags.from_settings(settings))
        readiness.register("database", database.ping)
        readiness.register("schema", SchemaGate(database).check)
    else:  # development without a database (config forbids this anywhere else)
        flags = SettingsFlagSource(settings)

    # Redis: sessions and rate limits. Also lazy. One circuit per process, shared, so an outage is detected once.
    redis = None
    sessions: SessionStore | None = None
    circuit = RedisCircuit()
    if settings.redis_url is not None:
        redis = create_redis_client(
            settings.redis_url.get_secret_value(), max_connections=settings.redis_max_connections
        )
        sessions = SessionStore(redis, circuit)
        readiness.register("redis", lambda: check_redis_readiness(redis))
    rate_limiter = RateLimiter(redis, circuit)  # without Redis: per-process counters only (development)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        # The token cipher is built at startup: in production it unwraps the data keys with KMS exactly once
        # (spec 8.3), and a misconfiguration should stop the deploy rather than fail the first sign-up.
        if settings.token_cipher_configured:
            app.state.cipher = await build_token_cipher(settings)
        try:
            async with open_providers(settings, CircuitBreakers(redis, circuit)) as app.state.providers:
                yield
        finally:
            if redis is not None:
                await redis.aclose()
            if database is not None:
                await database.dispose()

    app = FastAPI(
        title="PeachClub API",
        version="1.0.0",
        summary="Creator sign-up, connected social accounts and stats.",
        lifespan=lifespan,
        # Interactive docs outside production only; the OpenAPI JSON stays available in dev and staging.
        docs_url=None if settings.is_production else f"{API_PREFIX}/docs",
        redoc_url=None if settings.is_production else f"{API_PREFIX}/redoc",
        openapi_url=None if settings.is_production else f"{API_PREFIX}/openapi.json",
    )
    app.state.settings = settings
    app.state.db = database
    app.state.flags = flags
    app.state.readiness = readiness
    app.state.redis = redis
    app.state.redis_circuit = circuit
    app.state.sessions = sessions
    app.state.rate_limiter = rate_limiter
    app.state.cipher = None  # set in lifespan when configured; auth_context() checks

    security_headers = SecurityHeaders(hsts=not settings.is_development)
    register_exception_handlers(app, security_headers)
    _add_middleware(app, settings, security_headers)

    api = APIRouter(prefix=API_PREFIX)
    for router in (
        health_router,
        auth_router,
        two_factor_router,
        leaving_router,
        creators_router,
        social_router,
        webhooks_router,
    ):
        api.include_router(router)
    app.include_router(api)
    return app


def _add_middleware(app: FastAPI, settings: Settings, security_headers: SecurityHeaders) -> None:
    """Starlette runs the last-added middleware first. Resulting order, outermost to innermost:

    ProxyHeaders -> RequestLog -> SecurityHeaders -> HostCheck -> CORS -> UnhandledError -> routes

    - ProxyHeaders first, so everything after it sees the real client IP (only from FORWARDED_ALLOW_IPS).
    - Every response, including host rejections, CORS preflights and 500s, is logged and gets security headers.
    - UnhandledError is innermost, so a 500 still gets CORS headers and the request id.
    """
    app.add_middleware(UnhandledErrorMiddleware)
    if settings.cors_origins:  # only when the site and API are on different hosts (hosting-requirements.md)
        app.add_middleware(
            CORSMiddleware,
            allow_origins=settings.cors_origins,
            allow_credentials=True,
            allow_methods=["GET", "POST", "PATCH", "DELETE"],
            allow_headers=["Content-Type", "Authorization", "X-PeachClub-Client"],
            expose_headers=["X-Request-ID", "Retry-After"],  # the site reads Retry-After on 429/503
            max_age=600,
        )
    app.add_middleware(HostCheckMiddleware, allowed_hosts=settings.allowed_hosts)
    app.add_middleware(SecurityHeadersMiddleware, headers=security_headers)
    app.add_middleware(RequestLogMiddleware)
    # Uvicorn runs with --no-proxy-headers; this is the only place forwarded headers are trusted.
    app.add_middleware(ProxyHeadersMiddleware, trusted_hosts=settings.forwarded_allow_ips)
