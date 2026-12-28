"""Creator profiles and handles."""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any
from zoneinfo import ZoneInfo

from sqlalchemy import case, delete, func, null, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.modules.auth.models import CreatorTwoFactor
from app.modules.creators import profile_rules, rules
from app.modules.creators.models import BrandWork, Creator, CreatorProfile
from app.modules.creators.schemas import (
    BrandWorkEntry,
    ConnectedAccount,
    CreatorDetails,
    DetailsUpdate,
    HandleAvailability,
    Me,
    TwoFactorStatus,
)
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
        profile=await details(db, creator.id),
    )


async def change_lanes(db: AsyncSession, creator: Creator, lanes: Sequence[str], settings: Settings) -> Me:
    picked = rules.check_lanes(lanes, settings)
    await db.execute(update(Creator).where(Creator.id == creator.id).values(lanes=picked))
    await db.commit()
    creator.lanes = picked
    return await profile(db, creator)


# --- What creators tell about themselves (docs/M8-DESIGN.md) ---


async def details(db: AsyncSession, creator_id: uuid.UUID) -> CreatorDetails:
    saved = await db.scalar(select(CreatorProfile).where(CreatorProfile.creator_id == creator_id))
    if saved is None:
        return CreatorDetails()  # brand work is never saved without it
    work = await db.scalars(select(BrandWork).where(BrandWork.creator_id == creator_id).order_by(BrandWork.position))
    return CreatorDetails(
        city=saved.city,
        languages=saved.languages,
        topics=saved.topics,
        style=saved.style,
        brand_work=[
            BrandWorkEntry(brand=item.brand, url=item.url, year=item.year, checked=item.checked_at is not None)
            for item in work
        ],
        discoverable=saved.discoverable_since is not None,
        discoverable_since=saved.discoverable_since,
    )


async def save_details(db: AsyncSession, creator: Creator, change: DetailsUpdate) -> CreatorDetails:
    """Saves the fields that were sent, all or none. Two saves at once wait for each other at the profile's row."""
    sent = change.model_fields_set
    values: dict[str, Any] = {}
    if "city" in sent:
        values["city"] = profile_rules.check_city(change.city)
    if "languages" in sent:
        values["languages"] = profile_rules.check_languages(change.languages)
    if "topics" in sent:
        values["topics"] = profile_rules.check_topics(change.topics)
    if "style" in sent:
        values["style"] = profile_rules.check_style(change.style)
    if "discoverable_notice" in sent:
        values |= _discoverable(profile_rules.check_notice(change.discoverable_notice))
    work = None
    if "brand_work" in sent:
        work = profile_rules.check_brand_work(
            [(item.brand, item.url, item.year) for item in change.brand_work or ()],
            this_year=datetime.now(ZoneInfo("Asia/Kolkata")).year,
        )
    if sent:
        row = insert(CreatorProfile).values(creator_id=creator.id, **values)
        updates = values | {"updated_at": func.now()}
        if values.get("discoverable_notice"):  # agreed to this very text before: the first date counts
            same = CreatorProfile.discoverable_notice == values["discoverable_notice"]
            updates["discoverable_since"] = case((same, CreatorProfile.discoverable_since), else_=func.now())
        await db.execute(row.on_conflict_do_update(index_elements=[CreatorProfile.creator_id], set_=updates))
        if work is not None:
            await _replace_brand_work(db, creator.id, work)
        await db.commit()
    return await details(db, creator.id)


def _discoverable(notice: str | None) -> dict[str, Any]:
    return {"discoverable_notice": notice, "discoverable_since": func.now() if notice else None}


async def _replace_brand_work(db: AsyncSession, creator_id: uuid.UUID, work: Sequence[profile_rules.BrandWork]) -> None:
    """An entry is its post. One whose brand and year didn't change keeps our team's check."""
    urls = [item.url for item in work]
    await db.execute(delete(BrandWork).where(BrandWork.creator_id == creator_id, BrandWork.url.not_in(urls)))
    if not work:
        return
    rows = [{"creator_id": creator_id, "position": i, **item._asdict()} for i, item in enumerate(work)]
    statement = insert(BrandWork).values(rows)
    new = statement.excluded
    same = (BrandWork.brand == new.brand) & (BrandWork.year == new.year)
    await db.execute(
        statement.on_conflict_do_update(
            index_elements=[BrandWork.creator_id, BrandWork.url],
            set_={
                "position": new.position,
                "brand": new.brand,
                "year": new.year,
                "checked_at": case((same, BrandWork.checked_at), else_=null()),
                "updated_at": func.now(),
            },
        )
    )
