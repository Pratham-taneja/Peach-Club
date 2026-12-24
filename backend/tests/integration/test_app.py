"""HTTP-level behaviour of the M1 skeleton: health, errors, middleware, provider availability."""

from __future__ import annotations

from typing import Annotated

import pytest
from fastapi import APIRouter, Depends, Request
from fastapi.testclient import TestClient
from sqlalchemy import exc as sa_exc
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import AppError, DependencyUnavailableError, ErrorCode
from app.core.flags import SettingsFlagSource
from app.core.health import ReadinessRegistry
from app.db.session import get_session
from app.main import create_app
from tests.conftest import make_settings, production_settings


def test_liveness(client: TestClient) -> None:
    response = client.get("/api/v1/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_readiness_ok_when_all_checks_pass(client: TestClient) -> None:
    async def ok() -> None:
        return None

    client.app.state.readiness.register("db", ok)  # type: ignore[attr-defined]
    response = client.get("/api/v1/health/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "checks": {"db": True}}


def test_readiness_503_when_a_check_fails_without_leaking_details(client: TestClient) -> None:
    async def broken() -> None:
        raise ConnectionError("postgres://user:password@host refused")

    client.app.state.readiness.register("db", broken)  # type: ignore[attr-defined]
    response = client.get("/api/v1/health/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable", "checks": {"db": False}}
    assert "password" not in response.text


def test_security_headers_and_no_store_on_every_response(client: TestClient) -> None:
    for path in ("/api/v1/health", "/api/v1/does-not-exist"):
        response = client.get(path)
        assert response.headers["x-content-type-options"] == "nosniff"
        assert response.headers["x-frame-options"] == "DENY"
        assert response.headers["referrer-policy"] == "strict-origin-when-cross-origin"
        assert response.headers["content-security-policy"] == "default-src 'none'; frame-ancestors 'none'"
        assert response.headers["cache-control"] == "no-store"
        assert "strict-transport-security" not in response.headers  # development


def test_hsts_outside_development() -> None:
    staging = make_settings(
        env="staging", database_url="postgresql+asyncpg://u:p@127.0.0.1:1/db", redis_url="redis://127.0.0.1:1/0"
    )
    with TestClient(create_app(staging)) as client:
        assert "max-age" in client.get("/api/v1/health").headers["strict-transport-security"]


def test_request_id_is_generated_or_safely_echoed(client: TestClient) -> None:
    assert len(client.get("/api/v1/health").headers["x-request-id"]) == 32
    assert (
        client.get("/api/v1/health", headers={"X-Request-ID": "abcdef12-3456"}).headers["x-request-id"]
        == "abcdef12-3456"
    )
    injected = client.get("/api/v1/health", headers={"X-Request-ID": "bad\nvalue"}).headers["x-request-id"]
    assert injected != "bad\nvalue"


def test_unknown_route_uses_error_format(client: TestClient) -> None:
    response = client.get("/api/v1/nope")
    assert response.status_code == 404
    assert response.json() == {"error": {"code": "not_found", "message": "Not found.", "details": None}}


def test_untrusted_host_is_rejected(client: TestClient) -> None:
    response = client.get("/api/v1/auth/providers", headers={"Host": "evil.example"})
    assert response.status_code == 400
    assert response.headers["x-frame-options"] == "DENY"


@pytest.mark.usefixtures("production_app_without_aws")
def test_health_probes_skip_the_host_check() -> None:
    # Load balancers probe by instance IP; a strict Host allow-list must not mark every instance unhealthy.
    app = create_app(production_settings())
    # This test is about the host check only: no readiness checks, and flags from settings rather than the database.
    app.state.readiness = ReadinessRegistry()
    app.state.flags = SettingsFlagSource(production_settings())
    with TestClient(app) as client:
        assert client.get("/api/v1/health", headers={"Host": "10.0.3.17:8000"}).status_code == 200
        assert client.get("/api/v1/health/ready", headers={"Host": "10.0.3.17:8000"}).status_code == 200
        assert client.get("/api/v1/auth/providers", headers={"Host": "10.0.3.17:8000"}).status_code == 400
        assert client.get("/api/v1/auth/providers", headers={"Host": "peach.club"}).status_code == 200


def _app_with_test_routes(**overrides: object) -> TestClient:
    app = create_app(make_settings(**overrides))
    router = APIRouter()

    @router.get("/api/v1/_test/app-error")
    async def app_error() -> None:
        raise AppError(ErrorCode.HANDLE_TAKEN, "That handle is already taken.", 409)

    @router.get("/api/v1/_test/crash")
    async def crash() -> None:
        raise RuntimeError("secret internals")

    @router.get("/api/v1/_test/client-ip")
    async def client_ip(request: Request) -> dict[str, str | None]:
        return {"ip": request.client.host if request.client else None}

    @router.get("/api/v1/_test/validate")
    async def validate(days: int) -> dict[str, int]:
        return {"days": days}

    @router.get("/api/v1/_test/pool-exhausted")
    async def pool_exhausted() -> None:
        raise sa_exc.TimeoutError("QueuePool limit of size 10 overflow 10 reached")

    @router.get("/api/v1/_test/statement-timeout")
    async def statement_timeout() -> None:
        raise sa_exc.OperationalError("SELECT * FROM creators WHERE email = %s", {"email": "a@b.co"}, Exception())

    @router.get("/api/v1/_test/db-unreachable")
    async def db_unreachable() -> None:
        raise DependencyUnavailableError("database connect failed")

    @router.get("/api/v1/_test/needs-db")
    async def needs_db(session: Annotated[AsyncSession, Depends(get_session)]) -> None:
        return None

    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False)


def test_app_error_is_mapped() -> None:
    response = _app_with_test_routes().get("/api/v1/_test/app-error")
    assert response.status_code == 409
    assert response.json()["error"] == {
        "code": "handle_taken",
        "message": "That handle is already taken.",
        "details": None,
    }


def test_unhandled_exception_hides_internals_and_keeps_security_headers() -> None:
    response = _app_with_test_routes().get("/api/v1/_test/crash")
    assert response.status_code == 500
    assert response.json()["error"]["code"] == "internal_error"
    assert "secret internals" not in response.text
    assert response.headers["cache-control"] == "no-store"
    assert response.headers["x-content-type-options"] == "nosniff"


def test_database_outages_are_a_retryable_503_without_details() -> None:
    client = _app_with_test_routes()
    for path in ("pool-exhausted", "statement-timeout", "db-unreachable"):
        response = client.get(f"/api/v1/_test/{path}")
        assert response.status_code == 503, path
        assert response.json()["error"]["code"] == "service_unavailable"
        assert response.headers["retry-after"] == "5"
        assert "creators" not in response.text
        assert "a@b.co" not in response.text


def test_session_dependency_without_a_database_is_503() -> None:
    response = _app_with_test_routes().get("/api/v1/_test/needs-db")
    assert response.status_code == 503
    assert response.json()["error"]["code"] == "service_unavailable"


def test_validation_error_does_not_echo_input() -> None:
    response = _app_with_test_routes().get("/api/v1/_test/validate", params={"days": "SECRET_VALUE"})
    assert response.status_code == 422
    body = response.json()["error"]
    assert body["code"] == "validation_error"
    assert body["details"][0]["loc"] == ["query", "days"]
    assert "SECRET_VALUE" not in response.text


def test_cors_allows_listed_origin_only(client: TestClient) -> None:
    preflight = {"Access-Control-Request-Method": "POST", "Access-Control-Request-Headers": "x-peachclub-client"}
    allowed = client.options("/api/v1/health", headers={"Origin": "http://localhost:5173", **preflight})
    assert allowed.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert allowed.headers["access-control-allow-credentials"] == "true"
    denied = client.options("/api/v1/health", headers={"Origin": "https://evil.example", **preflight})
    assert "access-control-allow-origin" not in denied.headers


@pytest.mark.usefixtures("production_app_without_aws")
def test_docs_and_openapi_hidden_in_production() -> None:
    with TestClient(create_app(production_settings(allowed_hosts="peach.club,testserver"))) as client:
        assert client.get("/api/v1/docs").status_code == 404
        assert client.get("/api/v1/openapi.json").status_code == 404


def test_openapi_available_in_development_and_lists_error_codes(client: TestClient) -> None:
    spec = client.get("/api/v1/openapi.json").json()
    assert "/api/v1/auth/providers" in spec["paths"]
    assert "ig_not_professional" in spec["components"]["schemas"]["ErrorCode"]["enum"]


def test_providers_disabled_when_not_configured(client: TestClient) -> None:
    assert client.get("/api/v1/auth/providers").json() == {
        "signups_enabled": True,
        "instagram": {"enabled": False},
        "youtube": {"enabled": False},
    }


def test_providers_respect_configuration_and_kill_switches() -> None:
    settings = make_settings(
        ig_app_id="1",
        ig_app_secret="s",
        ig_config_id="2",
        ig_redirect_uri="https://example.test/cb",
        google_client_id="g",
        google_client_secret="s",
        google_redirect_uri="http://localhost:8000/cb",
        flag_youtube_enabled=False,
        flag_signups_enabled=False,
    )
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/auth/providers").json() == {
            "signups_enabled": False,
            "instagram": {"enabled": True},
            "youtube": {"enabled": False},
        }


def test_500_keeps_cors_and_request_id_for_allowed_origin() -> None:
    response = _app_with_test_routes().get(
        "/api/v1/_test/crash", headers={"Origin": "http://localhost:5173", "X-Request-ID": "support-ticket-42"}
    )
    assert response.status_code == 500
    assert response.headers["access-control-allow-origin"] == "http://localhost:5173"
    assert response.headers["x-request-id"] == "support-ticket-42"
    assert response.json()["error"]["code"] == "internal_error"


def test_forwarded_for_is_used_only_from_trusted_proxies() -> None:
    spoof = {"X-Forwarded-For": "203.0.113.9"}
    # TestClient's peer address is "testclient".
    trusted = _app_with_test_routes(forwarded_allow_ips="testclient")
    assert trusted.get("/api/v1/_test/client-ip", headers=spoof).json() == {"ip": "203.0.113.9"}
    untrusted = _app_with_test_routes(forwarded_allow_ips="10.0.0.0/16")
    assert untrusted.get("/api/v1/_test/client-ip", headers=spoof).json() == {"ip": "testclient"}
