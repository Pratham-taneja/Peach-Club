"""Handles and the creator's own profile."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter, Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.errors import error_responses
from app.core.rate_limit import rate_limit_dependency
from app.db.session import get_session
from app.modules.auth.deps import limit_creator_requests
from app.modules.creators import service
from app.modules.creators.models import Creator
from app.modules.creators.schemas import CreatorDetails, DetailsUpdate, HandleAvailability, Me, MeUpdate

router = APIRouter()

Db = Annotated[AsyncSession, Depends(get_session)]
CurrentCreator = Annotated[Creator, Depends(limit_creator_requests)]


@router.get(
    "/creators/handles/{handle}/availability",
    tags=["creators"],
    summary="Is this handle free?",
    response_model=HandleAvailability,
    responses=error_responses(429, 500, 503),
    dependencies=[Depends(rate_limit_dependency("handle_availability", limit=30, window_seconds=60))],
)
async def get_handle_availability(request: Request, handle: str, db: Db) -> HandleAvailability:
    return await service.handle_availability(db, handle, request.app.state.settings)


@router.get(
    "/me",
    tags=["me"],
    summary="The logged-in creator and their connected accounts",
    response_model=Me,
    responses=error_responses(401, 403, 429, 500, 503),
)
async def get_me(creator: CurrentCreator, db: Db) -> Me:
    return await service.profile(db, creator)


@router.patch(
    "/me",
    tags=["me"],
    summary="Change the creator's lanes",
    response_model=Me,
    responses=error_responses(400, 401, 403, 422, 429, 500, 503),
)
async def update_me(request: Request, body: MeUpdate, creator: CurrentCreator, db: Db) -> Me:
    return await service.change_lanes(db, creator, body.lanes, request.app.state.settings)


@router.patch(
    "/me/profile",
    tags=["me"],
    summary="Save what the creator tells about themselves",
    description=(
        "City, languages, topics, style, past brand work, and whether brands may find them. Fields left out stay as "
        "they are; null or an empty list clears one. If one field is refused, nothing is saved: `details` says which."
    ),
    response_model=CreatorDetails,
    responses=error_responses(400, 401, 403, 422, 429, 500, 503),
)
async def update_profile(body: DetailsUpdate, creator: CurrentCreator, db: Db) -> CreatorDetails:
    return await service.save_details(db, creator, body)
