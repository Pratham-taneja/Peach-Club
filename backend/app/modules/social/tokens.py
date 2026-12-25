"""A platform's tokens between memory and the ``social_accounts`` row, where they are always encrypted."""

from __future__ import annotations

from typing import Any

from sqlalchemy import func

from app.core.crypto import TokenCipher
from app.modules.social.providers.base import TokenSet

ERASED: dict[str, Any] = {"access_token_enc": None, "refresh_token_enc": None, "token_expires_at": None}


def token_columns(tokens: TokenSet, cipher: TokenCipher) -> dict[str, Any]:
    columns: dict[str, Any] = {
        "access_token_enc": cipher.encrypt(tokens.access_token),
        "token_expires_at": tokens.expires_at,
        "token_refreshed_at": tokens.refreshed_at or func.now(),
    }
    if tokens.refresh_token is not None:  # otherwise the stored one stays valid
        columns["refresh_token_enc"] = cipher.encrypt(tokens.refresh_token)
    if tokens.scopes is not None:
        columns["scopes"] = list(tokens.scopes)
    return columns
