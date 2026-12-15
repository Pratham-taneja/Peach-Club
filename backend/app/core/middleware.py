"""HTTP middleware, written as plain ASGI (cheaper per request than ``BaseHTTPMiddleware``).

- :class:`SecurityHeadersMiddleware`: security headers and ``Cache-Control: no-store`` on every response
  (spec section 8.1, plan section 3.1).
- :class:`RequestLogMiddleware`: one structured log line per request with a request id. It logs the path only,
  never the query string, because OAuth codes and tokens travel there. Uvicorn's own access log is disabled.
- :class:`HostCheckMiddleware`: ``Host`` allow-list, except for health probes (load balancers probe by IP).
"""

from __future__ import annotations

import re
import time
import uuid
from collections.abc import MutableMapping
from typing import Any

import structlog
from starlette.datastructures import MutableHeaders
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.types import ASGIApp, Message, Receive, Scope, Send

log = structlog.get_logger("peachclub.request")

REQUEST_ID_HEADER = "x-request-id"
_SAFE_REQUEST_ID = re.compile(r"^[A-Za-z0-9-]{8,64}$")
_DOCS_PATHS = ("/api/v1/docs", "/api/v1/redoc")
HEALTH_PATH_PREFIX = "/api/v1/health"


class SecurityHeaders:
    """Builds the header set once; shared by the middleware and the 500 handler (which runs outside it)."""

    def __init__(self, *, hsts: bool) -> None:
        self._common: dict[str, str] = {
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "strict-origin-when-cross-origin",
            "Cross-Origin-Resource-Policy": "same-origin",
        }
        if hsts:
            self._common["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"

    def apply(self, headers: MutableHeaders | MutableMapping[str, str], *, path: str) -> None:
        for name, value in self._common.items():
            headers[name] = value
        # Interactive docs (dev/staging only) need scripts and styles; everything else is JSON or a redirect.
        if not path.startswith(_DOCS_PATHS):
            headers["Content-Security-Policy"] = "default-src 'none'; frame-ancestors 'none'"
        # Never let a browser or CDN cache an API response (sessions, redirects with Set-Cookie, /me ...).
        if "cache-control" not in headers:
            headers["Cache-Control"] = "no-store"


class SecurityHeadersMiddleware:
    def __init__(self, app: ASGIApp, headers: SecurityHeaders) -> None:
        self.app = app
        self.headers = headers

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path: str = scope.get("path", "")

        async def send_with_headers(message: Message) -> None:
            if message["type"] == "http.response.start":
                self.headers.apply(MutableHeaders(scope=message), path=path)
            await send(message)

        await self.app(scope, receive, send_with_headers)


class RequestLogMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        request_id = _incoming_request_id(scope) or uuid.uuid4().hex
        structlog.contextvars.bind_contextvars(request_id=request_id)
        started = time.perf_counter()
        status = 500

        async def send_wrapper(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 1)
            path = scope.get("path", "")
            # Health probes run every few seconds per instance; keep them out of the logs unless they fail.
            if not (path.startswith(HEALTH_PATH_PREFIX) and status < 400):
                log.info("request", method=scope.get("method"), path=path, status=status, duration_ms=duration_ms)
            structlog.contextvars.unbind_contextvars("request_id")


def _incoming_request_id(scope: dict[str, Any] | Scope) -> str | None:
    for name, value in scope.get("headers", []):
        if name == REQUEST_ID_HEADER.encode():
            candidate = value.decode("latin-1")
            return candidate if _SAFE_REQUEST_ID.match(candidate) else None
    return None


class HostCheckMiddleware:
    """Reject requests whose ``Host`` isn't allowed, except health probes.

    Load balancer and container health checks address the instance by IP, so a strict allow-list would mark every
    instance unhealthy. Health endpoints return no data worth protecting, so they skip the check.
    """

    def __init__(self, app: ASGIApp, allowed_hosts: list[str]) -> None:
        self.app = app
        self.checked = TrustedHostMiddleware(app, allowed_hosts=allowed_hosts)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope.get("path", "").startswith(HEALTH_PATH_PREFIX):
            await self.app(scope, receive, send)
            return
        await self.checked(scope, receive, send)
