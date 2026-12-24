"""Creator profiles and handles."""

from __future__ import annotations

from collections.abc import Sequence

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.modules.auth.models import CreatorTwoFactor
from app.modules.creators import rules
from app.modules.creators.models import Creator
from app.modules.creators.schemas import ConnectedAccount, HandleAvailability, Me, TwoFactorStatus
from app.modules.social.models import SocialAccount
from app.modules.social.providers.base import Platform


async def handle_exists(db: AsyncSession, handle: str) -> bool:
    return await db.scalar(select(Creator.id).where(Creator.handle == handle)) is not None


async def handle_availability(db: AsyncSession, raw: str, settings: Settings) -> HandleAvailability:
    try:
        handle = rules.check_handle(raw, settings)
    except AppError as error:
        reason = "reserved" if error.code is ErrorCode.HANDLE_RESERVED else "invalid"
        return HandleAvailability(handle=raw.lower(), available=False, reason=reason)
    taken = await handle_exists(db, handle)
    return HandleAvailability(handle=handle, available=not taken, reason="taken" if taken else None)


async def profile(db: AsyncSession, creator: Creator) -> Me:
    accounts = await db.scalars(
        select(SocialAccount)
        .where(SocialAccount.creator_id == creator.id, SocialAccount.status != "revoked")
        .order_by(SocialAccount.created_at)
    )
    two_factor = await db.get(CreatorTwoFactor, creator.id)
    return Me(
        handle=creator.handle,
        lanes=creator.lanes,
        created_at=creator.created_at,
        accounts=[
            ConnectedAccount(
                platform=Platform(account.platform),
                username=account.username,
                display_name=account.display_name,
                status=account.status,
                last_synced_at=account.last_synced_at,
            )
            for account in accounts
        ],
        two_factor=TwoFactorStatus(
            enabled=two_factor is not None,
            recovery_codes_left=len(two_factor.recovery_code_hashes) if two_factor else 0,
        ),
    )


async def change_lanes(db: AsyncSession, creator: Creator, lanes: Sequence[str], settings: Settings) -> Me:
    picked = rules.check_lanes(lanes, settings)
    await db.execute(update(Creator).where(Creator.id == creator.id).values(lanes=picked))
    await db.commit()
    creator.lanes = picked
    return await profile(db, creator)
