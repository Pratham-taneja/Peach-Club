"""The creator's connected accounts and their stats (docs/M6-DESIGN.md)."""

from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import error_responses
from app.db.session import get_session
from app.modules.auth.deps import limit_creator_requests
from app.modules.creators.models import Creator
from app.modules.social import service
from app.modules.social.schemas import AccountStats, History, SocialAccounts, SyncStatus

router = APIRouter(prefix="/me/social-accounts", tags=["social accounts"])

Db = Annotated[AsyncSession, Depends(get_session)]
CurrentCreator = Annotated[Creator, Depends(limit_creator_requests)]


@router.get(
    "",
    summary="Connected accounts with their newest numbers",
    response_model=SocialAccounts,
    responses=error_responses(401, 403, 429, 500, 503),
)
async def list_accounts(request: Request, creator: CurrentCreator, db: Db) -> SocialAccounts:
    return SocialAccounts(accounts=await service.list_accounts(db, creator.id, request.app.state.settings))


@router.get(
    "/{account_id}/stats",
    summary="Newest numbers and audience of one account",
    response_model=AccountStats,
    responses=error_responses(401, 403, 404, 422, 429, 500, 503),
)
async def get_stats(request: Request, account_id: uuid.UUID, creator: CurrentCreator, db: Db) -> AccountStats:
    return await service.stats(db, creator.id, account_id, request.app.state.settings)


@router.get(
    "/{account_id}/history",
    summary="How the numbers changed, one point per day",
    response_model=History,
    responses=error_responses(401, 403, 404, 422, 429, 500, 503),
)
async def get_history(
    request: Request,
    account_id: uuid.UUID,
    creator: CurrentCreator,
    db: Db,
    days: Annotated[int, Query(ge=1, le=730)] = 90,
) -> History:
    return await service.history(db, creator.id, account_id, days, request.app.state.settings)


@router.post(
    "/{account_id}/sync",
    summary="Update the numbers now",
    description=(
        "Once an hour for Instagram, once in 6 hours for YouTube. The new numbers arrive within a minute or so: ask "
        "for the stats again."
    ),
    status_code=202,
    response_model=SyncStatus,
    responses=error_responses(401, 403, 404, 409, 422, 429, 500, 503),
)
async def update_now(account_id: uuid.UUID, creator: CurrentCreator, db: Db) -> SyncStatus:
    return await service.request_sync(db, creator.id, account_id)
