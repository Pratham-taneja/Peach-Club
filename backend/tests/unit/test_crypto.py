"""Unit tests for AES-256-GCM LocalKeyCipher and KmsEnvelopeCipher (spec section 8.3)."""

from __future__ import annotations

import base64
import json
import os
import sys
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.crypto import KmsEnvelopeCipher, LocalKeyCipher, build_token_cipher
from tests.conftest import make_settings


def _b64_key(byte: int = 1) -> str:
    return base64.b64encode(bytes([byte]) * 32).decode("ascii")


def test_local_cipher_round_trip_and_wire_format() -> None:
    raw_key = os.urandom(32)
    keys_json = json.dumps({"k1": base64.b64encode(raw_key).decode("ascii")})
    cipher = LocalKeyCipher.from_json(keys_json, "k1")

    token_a = cipher.encrypt("IGQVJ_secret_token")
    token_b = cipher.encrypt("IGQVJ_secret_token")
    assert token_a != token_b  # fresh 12-byte random nonce each time

    version, key_id, b64_payload = token_a.split(":", 2)
    assert version == "v1"
    assert key_id == "k1"

    # Verify exact wire layout: nonce (12B) | tag (16B) | ciphertext
    raw = base64.b64decode(b64_payload)
    nonce, tag, ct = raw[:12], raw[12:28], raw[28:]
    plaintext = AESGCM(raw_key).decrypt(nonce, ct + tag, b"v1:k1")
    assert plaintext == b"IGQVJ_secret_token"
    assert cipher.decrypt(token_a) == "IGQVJ_secret_token"


def test_local_cipher_supports_key_rotation() -> None:
    k1 = _b64_key(1)
    k2 = _b64_key(2)
    old_cipher = LocalKeyCipher.from_json(json.dumps({"k1": k1}), "k1")
    legacy_ciphertext = old_cipher.encrypt("refresh_token_1")

    rotated_cipher = LocalKeyCipher.from_json(json.dumps({"k1": k1, "k2": k2}), "k2")
    new_ciphertext = rotated_cipher.encrypt("refresh_token_2")

    assert new_ciphertext.startswith("v1:k2:")
    assert rotated_cipher.decrypt(legacy_ciphertext) == "refresh_token_1"
    assert rotated_cipher.decrypt(new_ciphertext) == "refresh_token_2"


@pytest.mark.parametrize(
    ("bad_token", "match"),
    [
        ("not-even-three-parts", "Malformed"),
        ("v2:k1:AAAA", "Unsupported token version"),
        ("v1:unknown:AAAA", "Unknown token encryption key"),
        ("v1:k1:not!base64!", "Malformed encrypted token payload"),
        (f"v1:k1:{base64.b64encode(b'short').decode('ascii')}", "too short"),
    ],
)
def test_local_cipher_rejects_malformed_tokens(bad_token: str, match: str) -> None:
    cipher = LocalKeyCipher.from_json(json.dumps({"k1": _b64_key(1)}), "k1")
    with pytest.raises(ValueError, match=match):
        cipher.decrypt(bad_token)


def test_local_cipher_rejects_tampered_ciphertext_or_swapped_key_id() -> None:
    cipher = LocalKeyCipher.from_json(json.dumps({"k1": _b64_key(1), "k2": _b64_key(2)}), "k1")
    encrypted = cipher.encrypt("secret")
    _, _, b64_payload = encrypted.split(":", 2)
    raw = bytearray(base64.b64decode(b64_payload))
    raw[-1] ^= 0xFF
    tampered = f"v1:k1:{base64.b64encode(bytes(raw)).decode('ascii')}"
    with pytest.raises(ValueError, match="authentication"):
        cipher.decrypt(tampered)

    # Swapping key_id fails AAD check even if another key existed with same bytes.
    with pytest.raises(ValueError, match="authentication"):
        cipher.decrypt(f"v1:k2:{b64_payload}")


def test_local_cipher_validates_key_sizes() -> None:
    with pytest.raises(ValueError, match="32 bytes"):
        LocalKeyCipher.from_json(json.dumps({"k1": base64.b64encode(b"short").decode("ascii")}), "k1")
    with pytest.raises(ValueError, match="not found"):
        LocalKeyCipher.from_json(json.dumps({"k1": _b64_key(1)}), "k2")
    with pytest.raises(ValueError, match="Invalid encryption key id"):
        LocalKeyCipher.from_json(json.dumps({"k:1": _b64_key(1)}), "k:1")
    with pytest.raises(ValueError, match="Invalid encryption key id"):
        LocalKeyCipher.from_json(json.dumps({"kück": _b64_key(1)}), "kück")


async def test_kms_envelope_cipher_decrypts_data_keys_once_at_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    raw_k1 = bytes([7]) * 32
    encrypted_blob = base64.b64encode(b"kms-wrapped-k1").decode("ascii")
    decrypt_calls: list[dict[str, object]] = []

    class FakeKms:
        def decrypt(self, **kwargs: object) -> dict[str, bytes]:
            decrypt_calls.append(kwargs)
            assert kwargs["CiphertextBlob"] == b"kms-wrapped-k1"
            return {"Plaintext": raw_k1}

    monkeypatch.setitem(
        sys.modules,
        "boto3",
        SimpleNamespace(client=lambda svc, region_name: FakeKms() if svc == "kms" else None),
    )
    cipher = await KmsEnvelopeCipher.create(
        json.dumps({"k1": encrypted_blob}),
        "k1",
        "ap-south-1",
        kms_key_id="arn:aws:kms:ap-south-1:123:key/abc",
    )
    assert len(decrypt_calls) == 1

    ct = cipher.encrypt("yt_refresh_token")
    assert cipher.decrypt(ct) == "yt_refresh_token"
    assert len(decrypt_calls) == 1  # subsequent encrypt/decrypt stay purely in memory


async def test_build_token_cipher_enforces_mode_and_config(monkeypatch: pytest.MonkeyPatch) -> None:
    with pytest.raises(ValueError, match="TOKEN_ENC_KEYS"):
        await build_token_cipher(make_settings(token_cipher="local"))

    settings = make_settings(
        token_cipher="local",
        token_enc_keys=json.dumps({"k1": _b64_key(3)}),
        token_enc_active_key_id="k1",
    )
    cipher = await build_token_cipher(settings)
    assert cipher.decrypt(cipher.encrypt("hello")) == "hello"

    # KMS mode rejects missing encrypted keys.
    with pytest.raises(ValueError, match="TOKEN_DATA_KEYS_ENCRYPTED"):
        await build_token_cipher(make_settings(token_cipher="kms"))
