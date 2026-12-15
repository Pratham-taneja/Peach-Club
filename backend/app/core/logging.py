"""Structured JSON logging with redaction (spec section 8.1).

The redaction processor runs on every log event, at any nesting depth:
- values under keys that look sensitive (token, secret, password, authorization, cookie, code, email, phone)
  become ``"[REDACTED]"``;
- URLs lose their query string and fragment, because Instagram puts tokens in query strings;
- free-form text (messages, exception text) is scrubbed for ``key=value`` / ``key: value`` pairs with a sensitive
  key, ``Bearer``/``Basic`` credentials, JWT-looking strings, email addresses and phone numbers.

Keys that only *contain* "code" but are safe and useful (``status_code``, ``error_code``) are allow-listed.
"""

from __future__ import annotations

import logging
import re
import sys
from collections.abc import Mapping
from typing import Any

import structlog
from structlog.typing import EventDict, WrappedLogger

REDACTED = "[REDACTED]"
_SENSITIVE_KEY = re.compile(r"token|secret|password|authorization|cookie|code|email|phone", re.IGNORECASE)
_SAFE_KEYS = frozenset({"status_code", "error_code", "http_status_code", "exit_code"})
_URL_WITH_QUERY = re.compile(r"(https?://[^\s?#\"']+)[?#][^\s\"']*", re.IGNORECASE)
_MAX_DEPTH = 6
# Longer strings are truncated before scrubbing: logs don't need them, and it bounds the cost per log line.
MAX_LOGGED_STRING = 8192

# Free-text patterns. The key list mirrors _SENSITIVE_KEY; the lookbehind keeps `status_code=500` intact.
# A key is sensitive if any part of it names a secret: `code`, `authorization_code`, `oauth_code`, `access-token`,
# `X-Api-Key`, `pc_session`... Known-safe keys (`status_code`, `error_code`) are excluded by the lookahead.
_SENSITIVE_WORD = r"(?:token|secret|password|passwd|code|cookie|session|oauth|authorization|api[_-]?key|email|phone)"
_SAFE_KEY_AHEAD = r"(?!(?:http_)?status_code\b|error_code\b|exit_code\b)"
_KV_SECRET = re.compile(
    rf"(?<![A-Za-z0-9_-]){_SAFE_KEY_AHEAD}([A-Za-z0-9_-]{{0,40}}?{_SENSITIVE_WORD}[A-Za-z0-9_-]{{0,40}})"
    r"([\"']?\s*[=:]\s*)(\"[^\"]*\"|'[^']*'|[^\s,;&}\]]+)",
    re.IGNORECASE,
)
_COOKIE_HEADER = re.compile(r"\b(set-cookie|cookie)(\s*:\s*)[^\r\n]+", re.IGNORECASE)
_AUTH_SCHEME = re.compile(r"\b(Bearer|Basic)\s+[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_JWT = re.compile(r"\beyJ[A-Za-z0-9_-]{5,8192}\.[A-Za-z0-9_-]{5,8192}\.[A-Za-z0-9_-]{5,8192}")
# Bounded quantifiers + a "start of token" lookbehind keep these linear-time on long, space-free input
# (an unbounded `[...]+@` is quadratic: 100k characters took ~28 s before this).
_EMAIL = re.compile(r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]{1,64}@[A-Za-z0-9.-]{1,253}\.[A-Za-z]{2,24}")
_PHONE = re.compile(r"(?<![\w])\+\d[\d\s-]{7,16}\d")


def scrub_text(text: str) -> str:
    """Remove credentials and personal data from free-form text. Safe to call on any string."""
    # Order matters: whole-header and scheme patterns first, so `Authorization: Bearer x` loses the credential
    # itself rather than only the word "Bearer".
    if len(text) > MAX_LOGGED_STRING:
        text = text[:MAX_LOGGED_STRING] + "...[truncated]"
    text = _URL_WITH_QUERY.sub(r"\1", text)
    text = _COOKIE_HEADER.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", text)
    text = _AUTH_SCHEME.sub(lambda m: f"{m.group(1)} {REDACTED}", text)
    text = _JWT.sub(REDACTED, text)
    text = _KV_SECRET.sub(lambda m: f"{m.group(1)}{m.group(2)}{REDACTED}", text)
    text = _EMAIL.sub(REDACTED, text)
    return _PHONE.sub(REDACTED, text)


def _is_sensitive(key: str) -> bool:
    return key.lower() not in _SAFE_KEYS and bool(_SENSITIVE_KEY.search(key))


def _scrub(value: Any, depth: int = 0) -> Any:
    if depth > _MAX_DEPTH:
        return REDACTED
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, Mapping):
        return {
            k: (REDACTED if isinstance(k, str) and _is_sensitive(k) else _scrub(v, depth + 1)) for k, v in value.items()
        }
    if isinstance(value, list | tuple | set):
        return [_scrub(item, depth + 1) for item in value]
    return value


def redact_processor(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    """structlog processor: redact sensitive keys and strip URL query strings everywhere in the event."""
    scrubbed: EventDict = {}
    for key, value in event_dict.items():
        if key == "exc_info":  # handled by format_exc_info after this processor
            scrubbed[key] = value
        elif _is_sensitive(key):
            scrubbed[key] = REDACTED
        else:
            scrubbed[key] = _scrub(value)
    return scrubbed


def _scrub_exception_text(_: WrappedLogger, __: str, event_dict: EventDict) -> EventDict:
    # Rendered tracebacks include exception messages, which may carry URLs, tokens or emails.
    if isinstance(event_dict.get("exception"), str):
        event_dict["exception"] = scrub_text(event_dict["exception"])
    return event_dict


def configure_logging(level: str = "INFO", *, json: bool = True) -> None:
    """Configure structlog and route stdlib logging (uvicorn, httpx, arq) through the same pipeline."""
    shared: list[Any] = [
        structlog.contextvars.merge_contextvars,
        structlog.stdlib.add_log_level,
        structlog.stdlib.add_logger_name,
        structlog.processors.TimeStamper(fmt="iso", utc=True),
        redact_processor,
    ]
    renderer: Any = structlog.processors.JSONRenderer() if json else structlog.dev.ConsoleRenderer()

    structlog.configure(
        processors=[*shared, structlog.stdlib.ProcessorFormatter.wrap_for_formatter],
        logger_factory=structlog.stdlib.LoggerFactory(),
        wrapper_class=structlog.stdlib.BoundLogger,
        cache_logger_on_first_use=True,
    )

    formatter = structlog.stdlib.ProcessorFormatter(
        foreign_pre_chain=shared,
        processors=[
            structlog.stdlib.ProcessorFormatter.remove_processors_meta,
            structlog.processors.format_exc_info,
            _scrub_exception_text,
            renderer,
        ],
    )
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(formatter)

    root = logging.getLogger()
    root.handlers[:] = [handler]
    root.setLevel(level.upper())

    # Uvicorn's access log prints full URLs including OAuth query strings: our RequestLogMiddleware replaces it.
    logging.getLogger("uvicorn.access").disabled = True
    for name in ("uvicorn", "uvicorn.error"):
        logging.getLogger(name).handlers[:] = []
        logging.getLogger(name).propagate = True
    # httpx logs every request URL at INFO; keep it at WARNING so provider URLs never reach the logs.
    logging.getLogger("httpx").setLevel(logging.WARNING)
    logging.getLogger("httpcore").setLevel(logging.WARNING)
