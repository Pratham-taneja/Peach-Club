"""Six-digit authenticator codes (RFC 6238) and recovery codes. Pure functions: no storage, no clock of their own."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets

STEP_SECONDS = 30
DIGITS = 6
DRIFT_STEPS = 1  # phones' clocks are often a few seconds off
RECOVERY_CODE_COUNT = 10


def new_secret() -> str:
    """160 random bits, as the base32 text authenticator apps expect."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii")


def _code_at(key: bytes, step: int) -> str:
    # SHA-1 is what every authenticator app supports. Its known weaknesses don't affect HMAC.
    digest = hmac.new(key, step.to_bytes(8, "big"), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    number = int.from_bytes(digest[offset : offset + 4], "big") & 0x7FFFFFFF
    return str(number % 10**DIGITS).zfill(DIGITS)


def matching_step(secret: str, code: str, *, now: float) -> int | None:
    """The time step this code belongs to, or None if it is wrong. The caller must refuse a step already used."""
    if len(code) != DIGITS or not code.isascii() or not code.isdigit():
        return None
    key = base64.b32decode(secret)
    current = int(now) // STEP_SECONDS
    found = None
    for step in range(current - DRIFT_STEPS, current + DRIFT_STEPS + 1):
        if hmac.compare_digest(_code_at(key, step), code):
            found = step
    return found


def new_recovery_codes() -> list[str]:
    """Ten one-time codes such as ``k3xw-9f2a-...`` with 80 random bits each: too many to guess, even offline."""

    def one() -> str:
        text = base64.b32encode(secrets.token_bytes(10)).decode("ascii").lower()
        return "-".join(text[i : i + 4] for i in range(0, len(text), 4))

    return [one() for _ in range(RECOVERY_CODE_COUNT)]


def hash_recovery_code(creator_id: str, code: str) -> str:
    """What the database stores. Spaces, dashes and capitals don't matter when typing a code."""
    canonical = "".join(char for char in code.lower() if char.isalnum())
    return hashlib.sha256(f"{creator_id}:{canonical}".encode()).hexdigest()
