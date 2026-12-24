"""Database side of sign-in: find, create and update creators and their accounts. Short transactions only."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import TokenCipher
from app.modules.auth.models import CreatorTwoFactor
from app.modules.creators.models import Creator
from app.modules.social.models import SocialAccount
from app.modules.social.providers.base import Platform, Profile, TokenSet


@dataclass(frozen=True, slots=True)
class KnownAccount:
    id: uuid.UUID
    platform_user_id: str
    status: str
    has_refresh_token: bool
    creator_id: uuid.UUID
    creator_status: str
    two_factor: bool


class HandleTakenError(Exception):
    pass


class AccountTakenError(Exception):
    """Someone connected this account a moment ago."""


async def find_accounts(db: AsyncSession, platform: Platform, ids: Sequence[str]) -> list[KnownAccount]:
    rows = await db.execute(
        select(SocialAccount, Creator.status, CreatorTwoFactor.creator_id)
        .join(Creator, Creator.id == SocialAccount.creator_id)
        .outerjoin(CreatorTwoFactor, CreatorTwoFactor.creator_id == Creator.id)
        .where(SocialAccount.platform == platform, SocialAccount.platform_user_id.in_(ids))
    )
    return [
        KnownAccount(
            id=account.id,
            platform_user_id=account.platform_user_id,
            status=account.status,
            has_refresh_token=account.refresh_token_enc is not None,
            creator_id=account.creator_id,
            creator_status=creator_status,
            two_factor=two_factor is not None,
        )
        for account, creator_status, two_factor in rows
    ]


def _token_columns(tokens: TokenSet, cipher: TokenCipher) -> dict[str, Any]:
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


async def save_tokens(
    db: AsyncSession, account: KnownAccount, tokens: TokenSet, cipher: TokenCipher, *, reactivate: bool
) -> bool:
    """False if the account changed hands or was disconnected meanwhile (unless ``reactivate``)."""
    changes = _token_columns(tokens, cipher) | {"status": "active"}
    if account.status != "active":
        changes["next_sync_at"] = func.now()
    query = update(SocialAccount).where(SocialAccount.id == account.id, SocialAccount.creator_id == account.creator_id)
    if not reactivate:
        query = query.where(SocialAccount.status != "revoked")
    updated = await db.scalar(query.values(changes).returning(SocialAccount.id))
    await db.commit()
    return updated is not None


async def create_creator(
    db: AsyncSession,
    *,
    handle: str,
    lanes: list[str],
    terms_version: str,
    platform: Platform,
    profile: Profile,
    tokens: TokenSet,
    cipher: TokenCipher,
) -> uuid.UUID:
    """The creator and their first account in one transaction: both or neither."""
    creator = Creator(handle=handle, lanes=lanes, terms_version=terms_version, terms_accepted_at=func.now())
    db.add(creator)
    try:
        await db.flush()
        _add(db, creator.id, platform=platform, profile=profile, tokens=tokens, cipher=cipher)
        await db.commit()
    except IntegrityError as error:
        await db.rollback()
        raise _taken(error) from None
    return creator.id


async def add_account(
    db: AsyncSession,
    creator_id: uuid.UUID,
    *,
    platform: Platform,
    profile: Profile,
    tokens: TokenSet,
    cipher: TokenCipher,
) -> None:
    _add(db, creator_id, platform=platform, profile=profile, tokens=tokens, cipher=cipher)
    try:
        await db.commit()
    except IntegrityError as error:
        await db.rollback()
        raise _taken(error) from None


def _add(
    db: AsyncSession,
    creator_id: uuid.UUID,
    *,
    platform: Platform,
    profile: Profile,
    tokens: TokenSet,
    cipher: TokenCipher,
) -> None:
    db.add(
        SocialAccount(  # due for its first sync at once (next_sync_at defaults to now)
            creator_id=creator_id,
            platform=platform,
            platform_user_id=profile.platform_user_id,
            username=profile.username,
            display_name=profile.display_name,
            avatar_url=profile.avatar_url,
            **_token_columns(tokens, cipher),
        )
    )


def _taken(error: IntegrityError) -> Exception:
    """Two people at once: the database's unique constraints decide, and this says which one was hit."""
    constraint = getattr(getattr(error.orig, "__cause__", None), "constraint_name", None)
    if constraint == "uq_creators_handle":
        return HandleTakenError()
    if constraint == "uq_social_accounts_platform_platform_user_id":
        return AccountTakenError()
    return error
