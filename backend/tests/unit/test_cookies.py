"""Cookie flags: what browsers enforce for us (docs/M5-DESIGN.md section 2)."""

from __future__ import annotations

import pytest
from fastapi import Response

from app.core.cookies import OAUTH_COOKIE, PENDING_COOKIE, SESSION_COOKIE, clear_cookie, set_cookie
from app.core.security import SessionData, pkce_challenge, pkce_verifier
from tests.conftest import make_settings, production_settings


@pytest.mark.parametrize("name", [SESSION_COOKIE, OAUTH_COOKIE, PENDING_COOKIE])
def test_production_cookies_cannot_be_planted_read_or_sent_elsewhere(name: str) -> None:
    response = Response()
    set_cookie(response, name, "value", production_settings(), max_age=60)
    header = response.headers["set-cookie"]
    assert header.startswith(f"__Host-{name}=value;")
    attributes = {part.strip().lower() for part in header.split(";")[1:]}
    assert attributes == {"httponly", "secure", "samesite=lax", "path=/", "max-age=60"}  # and no Domain


def test_development_has_no_https_so_no_prefix() -> None:
    response = Response()
    set_cookie(response, SESSION_COOKIE, "value", make_settings(), max_age=60)
    assert response.headers["set-cookie"].startswith("pc_session=value;")
    assert "secure" not in response.headers["set-cookie"].lower()


def test_clearing_keeps_the_flags_or_browsers_would_ignore_it() -> None:
    response = Response()
    clear_cookie(response, SESSION_COOKIE, production_settings())
    header = response.headers["set-cookie"].lower()
    assert header.startswith("__host-pc_session=")
    assert "max-age=0" in header
    assert "secure" in header


def test_pkce_matches_the_rfc_7636_example() -> None:
    assert pkce_challenge("dBjftJeZ4CVP-mB92K27uhbUJU1p1r_wW1gFWFOEjXk") == (
        "E9Melhoa2OwvFrEMTJguCHaoeK1t8URWbuGJSstw-cM"
    )


def test_pkce_verifier_is_secret_and_specific_to_one_sign_in() -> None:
    verifier = pkce_verifier("state-1", "secret")
    assert 43 <= len(verifier) <= 128
    assert verifier == pkce_verifier("state-1", "secret")
    assert verifier not in {pkce_verifier("state-2", "secret"), pkce_verifier("state-1", "other")}


@pytest.mark.parametrize("created_at", ["", "yesterday", "2026-12-24T10:00:00"])
def test_a_session_with_an_unreadable_start_is_over(created_at: str) -> None:
    data = SessionData(creator_id="x", created_at=created_at)
    assert data.lifetime_seconds() <= 0
    assert not data.is_recent
