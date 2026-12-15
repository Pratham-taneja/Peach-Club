from __future__ import annotations

import json
import logging
import time

import pytest
import structlog

from app.core.logging import REDACTED, configure_logging, redact_processor, scrub_text


def _redact(**event: object) -> dict[str, object]:
    return dict(redact_processor(None, "info", dict(event)))


def test_sensitive_keys_are_redacted_at_top_level() -> None:
    out = _redact(event="x", access_token="abc", Authorization="Bearer abc", email="a@b.c", phone="+91")
    assert out["access_token"] == out["Authorization"] == out["email"] == out["phone"] == REDACTED
    assert out["event"] == "x"


def test_sensitive_keys_are_redacted_when_nested() -> None:
    out = _redact(event="x", payload={"profile": {"refresh_token": "r", "name": "ok"}, "items": [{"code": "c"}]})
    assert out["payload"] == {"profile": {"refresh_token": REDACTED, "name": "ok"}, "items": [{"code": REDACTED}]}


def test_safe_code_keys_are_kept() -> None:
    out = _redact(event="x", status_code=502, error_code="handle_taken")
    assert out["status_code"] == 502
    assert out["error_code"] == "handle_taken"


def test_query_strings_are_stripped_from_urls_anywhere() -> None:
    url = "https://graph.instagram.com/v25.0/me?fields=id&access_token=SECRET"
    out = _redact(event=f"GET {url} failed", nested={"url": url})
    assert "SECRET" not in json.dumps(out)
    assert out["event"] == "GET https://graph.instagram.com/v25.0/me failed"


def test_rendered_exception_text_is_scrubbed(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)
    log = structlog.get_logger("test")
    try:
        raise RuntimeError("call to https://graph.instagram.com/me?access_token=SECRET failed")
    except RuntimeError as exc:
        log.error("boom", exc_info=exc)
    logging.getLogger().handlers[0].flush()
    output = capsys.readouterr().out
    assert "boom" in output
    assert "SECRET" not in output


@pytest.mark.parametrize(
    ("text", "leaked"),
    [
        ("OAuth failed: code=AQBx123 state=ok", "AQBx123"),
        ("exchange failed access_token=IGQVJ_secret refresh_token: 'r3fr3sh'", "IGQVJ_secret"),
        ("exchange failed access_token=IGQVJ_secret refresh_token: 'r3fr3sh'", "r3fr3sh"),
        ('{"client_secret": "s3cr3t-value"}', "s3cr3t-value"),
        ("headers: Authorization: Bearer ya29.a0Af_secret", "ya29.a0Af_secret"),
        ("Cookie: pc_session=abc123; other=value", "abc123"),
        ("Cookie: pc_session=abc123; other=value", "other=value"),
        ("id token eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.c2lnbmF0dXJl here", "eyJhbGciOiJIUzI1NiJ9"),
        ("creator priya@example.com failed", "priya@example.com"),
        ("sms to +91 98765 43210 failed", "98765 43210"),
        ("exchange failed authorization_code=AUTHCODE1", "AUTHCODE1"),
        ("callback oauth_code=AUTHCODE2", "AUTHCODE2"),
        ("access-token: TOKEN3", "TOKEN3"),
        ("X-Api-Key: KEY4", "KEY4"),
        ("apikey=KEY5&x=1", "KEY5"),
        ("pc_session=SESSION6", "SESSION6"),
        ('{"ig_access_token": "TOKEN7"}', "TOKEN7"),
    ],
)
def test_free_text_is_scrubbed(text: str, leaked: str) -> None:
    assert leaked not in scrub_text(text)


def test_free_text_keeps_safe_values() -> None:
    text = "provider returned status_code=502 error_code=handle_taken http_status_code=429 exit_code=1 in 120ms"
    assert scrub_text(text) == text


def test_exception_message_with_token_is_scrubbed_in_output(capsys: pytest.CaptureFixture[str]) -> None:
    configure_logging("INFO", json=True)
    log = structlog.get_logger("test")
    try:
        raise ValueError("OAuth failed: code=AUTHCODE access_token=TOKENVALUE for priya@example.com")
    except ValueError as exc:
        log.error("oauth_failed", exc_info=exc, detail="Bearer abc.def.ghi")
    output = capsys.readouterr().out
    for secret in ("AUTHCODE", "TOKENVALUE", "priya@example.com", "abc.def.ghi"):
        assert secret not in output


@pytest.mark.parametrize(
    "hostile",
    [
        "a" * 50_000 + "@" + "b" * 50_000,  # was ~28 s with an unbounded email pattern
        "https://" + "a" * 100_000,
        "eyJ" + "a" * 50_000 + "." + "b" * 50_000,
        "a." * 50_000,
        "x_" * 50_000 + "code=1",
    ],
)
def test_scrubbing_stays_fast_on_hostile_input(hostile: str) -> None:
    started = time.perf_counter()
    out = scrub_text(hostile)
    assert time.perf_counter() - started < 0.2  # generous: real cost is ~1 ms
    assert out.endswith("...[truncated]")
