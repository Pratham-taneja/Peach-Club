"""One error format for every response (spec section 7.1).

    {"error": {"code": "handle_taken", "message": "That handle is already taken.", "details": null}}

Services raise :class:`AppError`. The handlers registered by :func:`register_exception_handlers` turn it, request
validation errors and HTTP errors into that shape. Unexpected exceptions are caught by
:class:`UnhandledErrorMiddleware`, which sits *inside* the CORS, request-id and security-header middleware so a
500 still carries all of them. Tracebacks are logged, never returned.
"""

from __future__ import annotations

from enum import StrEnum
from http import HTTPStatus
from typing import Any

import structlog
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from redis.exceptions import RedisError
from sqlalchemy import exc as sa_exc
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.core.middleware import SecurityHeaders

log = structlog.get_logger(__name__)


class ErrorCode(StrEnum):
    """Every error code the API can return. Exposed in OpenAPI so the frontend can map each to friendly text."""

    VALIDATION_ERROR = "validation_error"
    INVALID_HANDLE = "invalid_handle"
    HANDLE_RESERVED = "handle_reserved"
    HANDLE_TAKEN = "handle_taken"
    INVALID_LANES = "invalid_lanes"
    INVALID_PROFILE = "invalid_profile"  # details: which field, and which entry of a list
    CONTACT_DETAILS = "contact_details"  # a phone number, address or link where brands will read it
    NOT_AUTHENTICATED = "not_authenticated"
    FORBIDDEN = "forbidden"
    NOT_FOUND = "not_found"
    METHOD_NOT_ALLOWED = "method_not_allowed"
    RATE_LIMITED = "rate_limited"
    ACCESS_DENIED = "access_denied"
    MISSING_PERMISSIONS = "missing_permissions"
    SESSION_EXPIRED = "session_expired"
    STATE_MISMATCH = "state_mismatch"
    NO_ACCOUNT = "no_account"
    ACCOUNT_LINKED_ELSEWHERE = "account_linked_elsewhere"
    NO_YOUTUBE_CHANNEL = "no_youtube_channel"
    # Eligibility gates (decision D1). These replace the spec's single `not_professional_account`.
    IG_NOT_PROFESSIONAL = "ig_not_professional"
    BELOW_IG_THRESHOLD = "below_ig_threshold"
    BELOW_YT_THRESHOLD = "below_yt_threshold"
    YT_SUBSCRIBERS_HIDDEN = "yt_subscribers_hidden"
    NO_INSTAGRAM_ACCOUNT = "no_instagram_account"  # none was shared: a personal account, or in another portfolio
    TERMS_REQUIRED = "terms_required"
    ACCOUNT_INACTIVE = "account_inactive"  # suspended or deleted
    ACCOUNT_DELETED = "account_deleted"  # the creator asked for it; can be undone for a few days
    LAST_ACCOUNT = "last_account"
    NEEDS_RECONNECT = "needs_reconnect"  # we lost access: the creator has to connect the account again
    # Two-factor authentication
    INVALID_CODE = "invalid_code"
    INVALID_SIGNATURE = "invalid_signature"  # a request that claims to be from Meta
    LOGIN_AGAIN = "login_again"  # a sensitive change needs a log-in from the last few minutes
    TWO_FACTOR_ON = "two_factor_on"
    TWO_FACTOR_OFF = "two_factor_off"
    CONNECT_FAILED = "connect_failed"
    PLATFORM_UNAVAILABLE = "platform_unavailable"
    SIGNUPS_PAUSED = "signups_paused"  # kill switch (F3)
    SERVICE_UNAVAILABLE = "service_unavailable"  # database (or another dependency) briefly unreachable (F5)
    INTERNAL_ERROR = "internal_error"


class ErrorBody(BaseModel):
    code: ErrorCode
    message: str
    details: Any | None = None


class ErrorResponse(BaseModel):
    """Shape of every error response. Referenced in each endpoint's documented ``responses``."""

    error: ErrorBody


class AppError(Exception):
    """An expected, user-facing failure. Raise it from services; never put secrets in ``message``/``details``."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        status: int = HTTPStatus.BAD_REQUEST,
        details: Any | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status = int(status)
        self.details = details
        self.headers = headers  # e.g. Retry-After on 429


class DependencyUnavailableError(Exception):
    """A dependency (such as the database) can't be reached right now. Becomes a 503 the client may retry (plan F5)."""


# Failures that mean "the database is briefly unavailable", not "this code is wrong": connect refused or timed out,
# pool exhausted, server-side statement timeout, a connection dropped by a failover.
DATABASE_UNAVAILABLE_ERRORS: tuple[type[Exception], ...] = (
    DependencyUnavailableError,
    sa_exc.TimeoutError,
    sa_exc.OperationalError,
    sa_exc.InterfaceError,
)
RETRY_AFTER_SECONDS = "5"


def error_responses(*statuses: int) -> dict[int | str, dict[str, Any]]:
    """OpenAPI ``responses=`` entry documenting that these statuses return :class:`ErrorResponse`."""
    return {status: {"model": ErrorResponse, "description": HTTPStatus(status).phrase} for status in statuses}


def _error_json(
    status: int, code: ErrorCode, message: str, details: Any | None = None, headers: dict[str, str] | None = None
) -> JSONResponse:
    body = ErrorResponse(error=ErrorBody(code=code, message=message, details=details))
    return JSONResponse(status_code=status, content=body.model_dump(mode="json"), headers=headers)


_HTTP_STATUS_CODES: dict[int, tuple[ErrorCode, str]] = {
    404: (ErrorCode.NOT_FOUND, "Not found."),
    405: (ErrorCode.METHOD_NOT_ALLOWED, "Method not allowed."),
    401: (ErrorCode.NOT_AUTHENTICATED, "Please log in."),
    403: (ErrorCode.FORBIDDEN, "You don't have access to this."),
    429: (ErrorCode.RATE_LIMITED, "Too many requests. Please slow down."),
}


def register_exception_handlers(app: FastAPI, security_headers: SecurityHeaders) -> None:
    """Attach the handlers. ``security_headers`` is needed because 500 responses bypass user middleware."""

    @app.exception_handler(AppError)
    async def _app_error(_: Request, exc: AppError) -> JSONResponse:
        return _error_json(exc.status, exc.code, exc.message, exc.details, headers=exc.headers)

    @app.exception_handler(RequestValidationError)
    async def _validation_error(_: Request, exc: RequestValidationError) -> JSONResponse:
        # Only location, message and type: never echo the submitted input back (it may contain secrets).
        details = [
            {"loc": list(err.get("loc", ())), "msg": err.get("msg", ""), "type": err.get("type", "")}
            for err in exc.errors()
        ]
        return _error_json(422, ErrorCode.VALIDATION_ERROR, "Some fields are invalid.", details)

    @app.exception_handler(StarletteHTTPException)
    async def _http_error(_: Request, exc: StarletteHTTPException) -> JSONResponse:
        code, message = _HTTP_STATUS_CODES.get(exc.status_code, (ErrorCode.INTERNAL_ERROR, "Request failed."))
        return _error_json(exc.status_code, code, message, headers=getattr(exc, "headers", None))

    async def _dependency_unavailable(request: Request, exc: Exception) -> JSONResponse:
        # Log the type and SQLSTATE only: the exception text can include SQL parameters (user data).
        orig = getattr(exc, "orig", None)
        log.warning(
            "dependency_unavailable",
            path=request.url.path,
            error_type=type(exc).__name__,
            sqlstate=getattr(orig, "sqlstate", None),
        )
        return _error_json(
            503,
            ErrorCode.SERVICE_UNAVAILABLE,
            "We're having a temporary problem. Please try again in a moment.",
            headers={"Retry-After": RETRY_AFTER_SECONDS},
        )

    for error_type in (*DATABASE_UNAVAILABLE_ERRORS, RedisError):
        app.add_exception_handler(error_type, _dependency_unavailable)

    @app.exception_handler(Exception)
    async def _unhandled(request: Request, exc: Exception) -> JSONResponse:
        # Last resort, for failures inside middleware itself. Starlette runs this outside all user middleware,
        # so add security headers explicitly. Route errors never get here: UnhandledErrorMiddleware handles them.
        log.error("unhandled_exception", path=request.url.path, method=request.method, exc_info=exc)
        response = internal_error_response()
        security_headers.apply(response.headers, path=request.url.path)
        return response


def internal_error_response() -> JSONResponse:
    return _error_json(500, ErrorCode.INTERNAL_ERROR, "Something went wrong. Please try again.")


class UnhandledErrorMiddleware:
    """Turn an unexpected exception into the standard 500 JSON *inside* the middleware stack.

    Added innermost, so CORS headers (a browser can read the error), ``X-Request-ID`` (support can find the log
    line) and security headers all apply. If the response had already started, the exception is re-raised.
    """

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        started = False

        async def send_wrapper(message: Message) -> None:
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception as exc:
            log.error("unhandled_exception", path=scope.get("path"), method=scope.get("method"), exc_info=exc)
            if started:
                raise
            await internal_error_response()(scope, receive, send)
