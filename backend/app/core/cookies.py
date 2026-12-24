"""The API's three cookies, all strictly necessary (docs/M5-DESIGN.md section 2).

Outside development their names start with ``__Host-``. Browsers accept such a cookie only from this exact host over
HTTPS, so another subdomain (a hacked blog, say) can't plant one. Local development has no HTTPS, so no prefix there.
"""

from __future__ import annotations

from fastapi import Request, Response

from app.core.config import Settings

SESSION_COOKIE = "pc_session"
OAUTH_COOKIE = "pc_oauth"  # the signed state of one sign-in attempt
PENDING_COOKIE = "pc_pending"  # a sign-in waiting for a 2FA code or a choice of account


def cookie_name(name: str, settings: Settings) -> str:
    return name if settings.is_development else f"__Host-{name}"


def read_cookie(request: Request, name: str, settings: Settings) -> str | None:
    return request.cookies.get(cookie_name(name, settings)) or None


def set_cookie(response: Response, name: str, value: str, settings: Settings, *, max_age: int) -> None:
    response.set_cookie(
        key=cookie_name(name, settings),
        value=value,
        max_age=max_age,
        path="/",  # required by __Host-
        httponly=True,
        samesite="lax",
        secure=not settings.is_development,
    )


def clear_cookie(response: Response, name: str, settings: Settings) -> None:
    set_cookie(response, name, "", settings, max_age=0)
