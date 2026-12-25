"""Database side of sign-in: find, create and update creators and their accounts. Short transactions only."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.crypto import TokenCipher
from app.core.errors import AppError, ErrorCode
from app.modules.auth.models import CreatorTwoFactor
from app.modules.creators.models import Creator
from app.modules.social import removal, schedule
from app.modules.social.models import SocialAccount
from app.modules.social.providers.base import Platform, Profile, TokenSet
from app.modules.social.tokens import token_columns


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


async def lock_active_creator(db: AsyncSession, creator_id: uuid.UUID) -> None:
    """Everything that adds, removes or revives a creator's accounts takes this lock first, one after the other. So
    nothing can be added to a creator who is being deleted, and two disconnects can't remove both last accounts."""
    if await removal.lock_creator(db, creator_id) != "active":
        raise AppError(ErrorCode.ACCOUNT_INACTIVE, "This account isn't active. Please contact us.")


async def save_tokens(
    db: AsyncSession, account: KnownAccount, tokens: TokenSet, cipher: TokenCipher, *, reactivate: bool
) -> bool:
    """False if the account changed hands or was disconnected meanwhile (unless ``reactivate``).

    Also ends a running sync, which still has the old tokens, and calls off a planned erasing.
    """
    await lock_active_creator(db, account.creator_id)
    row = await db.scalar(
        select(SocialAccount)
        .where(SocialAccount.id == account.id, SocialAccount.creator_id == account.creator_id)
        .with_for_update()
    )
    if row is None or (row.status == "revoked" and not reactivate):
        return False
    changes = token_columns(tokens, cipher) | schedule.FINISHED
    changes |= {"status": "active", "connected_at": func.now(), "delete_after": None}
    changes |= {"sync_failures": 0, "sync_problem": None}
    if row.status != "active":
        nothing_yet = await removal.honour_deletion_requests(db, account.id) or row.last_synced_at is None
        # New creators have their own share of YouTube's quota. Someone who comes back still has numbers to look at.
        priority = schedule.FIRST if nothing_yet else schedule.REQUESTED
        changes |= {"next_sync_at": func.now(), "sync_priority": priority}
    elif row.sync_problem is not None:
        changes["next_sync_at"] = func.now()
    await db.execute(update(SocialAccount).where(SocialAccount.id == account.id).values(changes))
    await db.commit()
    return True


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
    await lock_active_creator(db, creator_id)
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
            **token_columns(tokens, cipher),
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
