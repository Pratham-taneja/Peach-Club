"""Six-digit codes against the published RFC 6238 test values."""

from __future__ import annotations

import pytest

from app.core.totp import RECOVERY_CODE_COUNT, hash_recovery_code, matching_step, new_recovery_codes, new_secret

RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"


@pytest.mark.parametrize(
    ("at", "code"),
    [
        (59, "287082"),
        (1111111109, "081804"),
        (1111111111, "050471"),
        (1234567890, "005924"),
        (2000000000, "279037"),
        (20000000000, "353130"),
    ],
)
def test_rfc_6238_values(at: int, code: str) -> None:
    assert matching_step(RFC_SECRET, code, now=at) == at // 30


@pytest.mark.parametrize(("drift", "accepted"), [(-60, False), (-30, True), (0, True), (30, True), (60, False)])
def test_one_step_of_clock_drift_is_allowed(drift: int, accepted: bool) -> None:
    code = "005924"  # the code at 1234567890
    assert (matching_step(RFC_SECRET, code, now=1234567890 + drift) is not None) is accepted


@pytest.mark.parametrize("code", ["", "00592", "0059244", "abcdef", "٠٠٥٩٢٤", "+05924", " 5924 "])
def test_malformed_codes_never_match(code: str) -> None:
    assert matching_step(RFC_SECRET, code, now=1234567890) is None


def test_new_secrets_are_long_and_different() -> None:
    first, second = new_secret(), new_secret()
    assert first != second
    assert len(first) == 32  # 160 bits in base32


def test_recovery_codes() -> None:
    codes = new_recovery_codes()
    assert len(set(codes)) == RECOVERY_CODE_COUNT == 10
    assert all(len(code.replace("-", "")) == 16 for code in codes)  # 80 random bits each
    code = codes[0]
    assert hash_recovery_code("creator", code) == hash_recovery_code("creator", f" {code.upper().replace('-', ' ')} ")
    assert hash_recovery_code("creator", code) != hash_recovery_code("other", code)
    assert code not in hash_recovery_code("creator", code)
