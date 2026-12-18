"""Envelope AES-256-GCM token encryption (spec section 8.3).

Ciphertext wire format: ``v1:<key_id>:<base64(nonce|tag|ciphertext)>``
where ``nonce`` is 12 bytes and ``tag`` is 16 bytes. Keys can be rotated by adding a new key ID and switching
``TOKEN_ENC_ACTIVE_KEY_ID`` while keeping older keys in the map for decryption.
"""

from __future__ import annotations

import base64
import binascii
import json
import os
from collections.abc import Mapping
from typing import Any, Protocol

import anyio
from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from app.core.config import Settings, TokenCipherKind

_FORMAT_VERSION = "v1"
_NONCE_BYTES = 12
_TAG_BYTES = 16
_AES_KEY_BYTES = 32


class TokenCipher(Protocol):
    def encrypt(self, plaintext: str) -> str: ...
    def decrypt(self, ciphertext: str) -> str: ...


def _validate_key_id(key_id: str) -> None:
    if not key_id or ":" in key_id or not key_id.isascii():
        raise ValueError(f"Invalid encryption key id: {key_id!r}.")


def _decode_aes_key(key_id: str, b64_value: str) -> bytes:
    _validate_key_id(key_id)
    try:
        raw = base64.b64decode(b64_value, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError(f"Encryption key {key_id!r} must be valid base64.") from exc
    if len(raw) != _AES_KEY_BYTES:
        raise ValueError(f"Encryption key {key_id!r} must decode to exactly {_AES_KEY_BYTES} bytes.")
    return raw


def _parse_key_map(raw_json: str) -> dict[str, str]:
    try:
        parsed: Any = json.loads(raw_json)
    except json.JSONDecodeError as exc:
        raise ValueError("Token encryption keys must be valid JSON.") from exc
    if not isinstance(parsed, dict) or not parsed:
        raise ValueError("Token encryption keys must be a non-empty JSON object.")
    out: dict[str, str] = {}
    for k, v in parsed.items():
        if not isinstance(k, str) or not isinstance(v, str):
            raise ValueError("Token encryption keys must map string key IDs to base64 strings.")
        out[k] = v
    return out


class LocalKeyCipher:
    """In-memory AES-256-GCM cipher backed by raw 32-byte keys (dev/test, or decrypted KMS data keys)."""

    def __init__(self, keys: Mapping[str, bytes], active_key_id: str) -> None:
        if not keys:
            raise ValueError("At least one encryption key is required.")
        if active_key_id not in keys:
            raise ValueError(f"Active key id {active_key_id!r} not found in encryption keys.")
        self._ciphers: dict[str, AESGCM] = {}
        for key_id, key_bytes in keys.items():
            _validate_key_id(key_id)
            if len(key_bytes) != _AES_KEY_BYTES:
                raise ValueError(f"Encryption key {key_id!r} must be {_AES_KEY_BYTES} bytes.")
            self._ciphers[key_id] = AESGCM(key_bytes)
        self._active_key_id = active_key_id

    @classmethod
    def from_json(cls, keys_json: str, active_key_id: str) -> LocalKeyCipher:
        key_map = _parse_key_map(keys_json)
        decoded = {key_id: _decode_aes_key(key_id, b64) for key_id, b64 in key_map.items()}
        return cls(decoded, active_key_id)

    def encrypt(self, plaintext: str) -> str:
        key_id = self._active_key_id
        nonce = os.urandom(_NONCE_BYTES)
        aad = f"{_FORMAT_VERSION}:{key_id}".encode("ascii")
        ct_and_tag = self._ciphers[key_id].encrypt(nonce, plaintext.encode("utf-8"), aad)
        ciphertext, tag = ct_and_tag[:-_TAG_BYTES], ct_and_tag[-_TAG_BYTES:]
        payload = base64.b64encode(nonce + tag + ciphertext).decode("ascii")
        return f"{_FORMAT_VERSION}:{key_id}:{payload}"

    def decrypt(self, ciphertext: str) -> str:
        parts = ciphertext.split(":", 2)
        if len(parts) != 3:
            raise ValueError("Malformed encrypted token.")
        version, key_id, b64_payload = parts
        if version != _FORMAT_VERSION:
            raise ValueError(f"Unsupported token version: {version!r}.")
        cipher = self._ciphers.get(key_id)
        if cipher is None:
            raise ValueError(f"Unknown token encryption key id: {key_id!r}.")
        try:
            raw = base64.b64decode(b64_payload, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("Malformed encrypted token payload.") from exc
        if len(raw) < _NONCE_BYTES + _TAG_BYTES:
            raise ValueError("Encrypted token payload is too short.")

        nonce = raw[:_NONCE_BYTES]
        tag = raw[_NONCE_BYTES : _NONCE_BYTES + _TAG_BYTES]
        ct = raw[_NONCE_BYTES + _TAG_BYTES :]
        aad = f"{_FORMAT_VERSION}:{key_id}".encode("ascii")
        try:
            plaintext = cipher.decrypt(nonce, ct + tag, aad)
        except InvalidTag as exc:
            raise ValueError("Encrypted token failed authentication.") from exc
        return plaintext.decode("utf-8")


def _decrypt_kms_data_keys_sync(encrypted_keys_json: str, region: str, kms_key_id: str | None) -> dict[str, bytes]:
    import boto3  # noqa: PLC0415

    key_map = _parse_key_map(encrypted_keys_json)
    kms = boto3.client("kms", region_name=region)
    plaintext_keys: dict[str, bytes] = {}
    for key_id, b64_blob in key_map.items():
        _validate_key_id(key_id)
        try:
            blob = base64.b64decode(b64_blob, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError(f"Encrypted data key {key_id!r} must be valid base64.") from exc
        kwargs: dict[str, Any] = {"CiphertextBlob": blob}
        if kms_key_id:
            kwargs["KeyId"] = kms_key_id
        response = kms.decrypt(**kwargs)
        raw_key = response.get("Plaintext")
        if not isinstance(raw_key, bytes) or len(raw_key) != _AES_KEY_BYTES:
            raise ValueError(f"KMS decrypted key {key_id!r} must be {_AES_KEY_BYTES} bytes.")
        plaintext_keys[key_id] = raw_key
    return plaintext_keys


class KmsEnvelopeCipher:
    """Production cipher that unwraps KMS-encrypted 32-byte data keys once at startup (spec section 8.3)."""

    def __init__(self, inner: LocalKeyCipher) -> None:
        self._inner = inner

    @classmethod
    async def create(
        cls,
        encrypted_keys_json: str,
        active_key_id: str,
        region: str,
        kms_key_id: str | None = None,
    ) -> KmsEnvelopeCipher:
        keys = await anyio.to_thread.run_sync(_decrypt_kms_data_keys_sync, encrypted_keys_json, region, kms_key_id)
        return cls(LocalKeyCipher(keys, active_key_id))

    def encrypt(self, plaintext: str) -> str:
        return self._inner.encrypt(plaintext)

    def decrypt(self, ciphertext: str) -> str:
        return self._inner.decrypt(ciphertext)


async def build_token_cipher(settings: Settings) -> TokenCipher:
    """Instantiate the configured :class:`TokenCipher` (never allows local keys in production)."""
    if settings.token_cipher is TokenCipherKind.KMS:
        if settings.token_data_keys_encrypted is None or not settings.token_enc_active_key_id:
            raise ValueError("TOKEN_CIPHER=kms requires TOKEN_DATA_KEYS_ENCRYPTED and TOKEN_ENC_ACTIVE_KEY_ID.")
        return await KmsEnvelopeCipher.create(
            settings.token_data_keys_encrypted.get_secret_value(),
            settings.token_enc_active_key_id,
            settings.aws_region,
            settings.kms_key_id,
        )

    if settings.is_production:
        raise ValueError("TOKEN_CIPHER=local is not allowed in production.")
    if settings.token_enc_keys is None or not settings.token_enc_active_key_id:
        raise ValueError("TOKEN_CIPHER=local requires TOKEN_ENC_KEYS and TOKEN_ENC_ACTIVE_KEY_ID.")
    return LocalKeyCipher.from_json(
        settings.token_enc_keys.get_secret_value(),
        settings.token_enc_active_key_id,
    )
