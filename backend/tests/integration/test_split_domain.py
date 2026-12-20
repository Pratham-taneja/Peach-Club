"""The split hosting layout: the site on peachclub.live, the API on api.peachclub.live (hosting-requirements.md).

Checks what a browser on the site needs from the API (CORS with credentials, readable Retry-After, CSRF that
accepts the site and nothing else) and that production refuses layouts that would break in browsers.
"""

from __future__ import annotations

from typing import Any

import pytest
from fastapi import APIRouter, Request
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.core.flags import SettingsFlagSource
from app.core.health import ReadinessRegistry
from app.core.security import CLIENT_HEADER_NAME, CLIENT_HEADER_VALUE, verify_csrf
from app.main import create_app
from tests.conftest import production_settings

SITE = "https://peachclub.live"
API = "https://api.peachclub.live"
SPLIT: dict[str, Any] = {
    "frontend_url": SITE,
    "api_base_url": API,
    "cors_origins": SITE,
    "allowed_hosts": "api.peachclub.live",
}


def _split_client() -> TestClient:
    settings = production_settings(**SPLIT)
    app = create_app(settings)
    app.state.readiness = ReadinessRegistry()
    app.state.flags = SettingsFlagSource(settings)
    router = APIRouter()

    @router.post("/api/v1/_test/mutate")
    async def mutate(request: Request) -> dict[str, bool]:
        verify_csrf(request, settings, auth_via_cookie=True)
        return {"ok": True}

    app.include_router(router)
    return TestClient(app, base_url=API)


# --- Configuration ------------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "overrides",
    [
        SPLIT,
        {**SPLIT, "frontend_url": "https://www.peachclub.live", "cors_origins": "https://www.peachclub.live"},
        {"frontend_url": SITE, "api_base_url": SITE, "allowed_hosts": "peachclub.live"},  # one domain, no CORS
    ],
)
def test_supported_layouts_are_accepted(overrides: dict[str, Any]) -> None:
    assert production_settings(**overrides).is_production


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({**SPLIT, "cors_origins": ""}, "CORS_ORIGINS must include the site's origin"),
        ({**SPLIT, "allowed_hosts": "peachclub.live"}, "ALLOWED_HOSTS must include the API's host"),
        ({**SPLIT, "api_base_url": "https://api.example.com", "allowed_hosts": "api.example.com"}, "subdomain"),
        # A look-alike domain is another site, not a subdomain.
        ({**SPLIT, "api_base_url": "https://evilpeachclub.live", "allowed_hosts": "evilpeachclub.live"}, "subdomain"),
        ({**SPLIT, "frontend_url": "http://peachclub.live"}, "FRONTEND_URL must use https"),
        ({**SPLIT, "cors_origins": "http://peachclub.live"}, "CORS_ORIGINS must use https"),
    ],
)
def test_layouts_that_would_break_in_browsers_are_refused(overrides: dict[str, Any], message: str) -> None:
    with pytest.raises(ValidationError, match=message):
        production_settings(**overrides)


# --- What the browser sees ------------------------------------------------------------------------------------


@pytest.mark.usefixtures("production_app_without_aws")
def test_site_may_call_the_api_with_cookies() -> None:
    with _split_client() as client:
        preflight = client.options(
            "/api/v1/_test/mutate",
            headers={
                "Origin": SITE,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": f"content-type,{CLIENT_HEADER_NAME.lower()}",
            },
        )
        assert preflight.status_code == 200
        assert preflight.headers["access-control-allow-origin"] == SITE
        assert preflight.headers["access-control-allow-credentials"] == "true"

        response = client.get("/api/v1/auth/providers", headers={"Origin": SITE})
        assert response.status_code == 200
        assert response.headers["access-control-allow-origin"] == SITE
        assert "retry-after" in response.headers["access-control-expose-headers"].lower()
        assert response.headers["cache-control"] == "no-store"


@pytest.mark.usefixtures("production_app_without_aws")
def test_other_origins_get_no_cors_access() -> None:
    with _split_client() as client:
        for origin in ("https://evil.example", "https://blog.peachclub.live", "http://peachclub.live"):
            preflight = client.options(
                "/api/v1/_test/mutate",
                headers={"Origin": origin, "Access-Control-Request-Method": "POST"},
            )
            assert preflight.status_code == 400
            assert "access-control-allow-origin" not in preflight.headers
            response = client.get("/api/v1/auth/providers", headers={"Origin": origin})
            assert "access-control-allow-origin" not in response.headers


@pytest.mark.usefixtures("production_app_without_aws")
def test_csrf_accepts_the_site_and_rejects_other_subdomains() -> None:
    with _split_client() as client:
        allowed = {CLIENT_HEADER_NAME: CLIENT_HEADER_VALUE, "Origin": SITE, "Sec-Fetch-Site": "same-site"}
        assert client.post("/api/v1/_test/mutate", headers=allowed).status_code == 200
        # Same site, but not the site's origin: e.g. a compromised blog.peachclub.live.
        sibling = {**allowed, "Origin": "https://blog.peachclub.live"}
        assert client.post("/api/v1/_test/mutate", headers=sibling).status_code == 403
        cross_site = {**allowed, "Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"}
        assert client.post("/api/v1/_test/mutate", headers=cross_site).status_code == 403
