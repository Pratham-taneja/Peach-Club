"""Meta's ``signed_request``: ``<signature>.<payload>``, both base64url (docs/M6-DESIGN.md section 4).

The signature is an HMAC-SHA256 of the payload with our app secret. It is checked before anything in the payload is
read.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http import HTTPStatus
from typing import Any

from app.core.errors import AppError, ErrorCode

MAX_ID_LENGTH = 100
_LATEST = 253402300799  # the year 9999


@dataclass(frozen=True, slots=True)
class MetaRequest:
    person_id: str = field(repr=False)
    issued_at: datetime


class BadSignatureError(Exception):
    pass


def read_signed_request(raw: str, secret: str) -> MetaRequest:
    """Raises :class:`BadSignatureError`, or ``AppError`` if Meta signed something we don't understand."""
    signature, dot, payload = raw.partition(".")
    if not dot or not raw.isascii():
        raise BadSignatureError
    expected = hmac.new(secret.encode(), payload.encode(), hashlib.sha256).digest()
    try:
        given = _decode(signature)
    except ValueError:
        raise BadSignatureError from None
    if not hmac.compare_digest(given, expected):
        raise BadSignatureError
    try:
        content = json.loads(_decode(payload))
    except ValueError:
        raise _unreadable() from None
    return _read(content)


def _read(content: Any) -> MetaRequest:
    if not isinstance(content, dict) or str(content.get("algorithm")).upper() != "HMAC-SHA256":
        raise _unreadable()
    person, issued_at = content.get("user_id"), content.get("issued_at")
    if isinstance(person, int) and not isinstance(person, bool):
        person = str(person)
    if not isinstance(person, str) or not 0 < len(person) <= MAX_ID_LENGTH:
        raise _unreadable()
    if isinstance(issued_at, bool) or not isinstance(issued_at, int) or not 0 < issued_at <= _LATEST:
        raise _unreadable()
    return MetaRequest(person, datetime.fromtimestamp(issued_at, UTC))


def _decode(text: str) -> bytes:
    try:
        return base64.b64decode(text + "=" * (-len(text) % 4), altchars=b"-_", validate=True)
    except binascii.Error as error:
        raise ValueError from error


def _unreadable() -> AppError:
    return AppError(ErrorCode.VALIDATION_ERROR, "Unreadable request.", HTTPStatus.BAD_REQUEST)
