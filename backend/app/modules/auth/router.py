"""Auth endpoints. M1: provider availability only."""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.core.errors import error_responses
from app.modules.auth import service
from app.modules.auth.schemas import ProvidersResponse

router = APIRouter(prefix="/auth", tags=["auth"])


@router.get(
    "/providers",
    summary="Which sign-in platforms are available right now",
    description=(
        "The login page calls this on load. If it fails or times out, the page shows a maintenance message "
        "instead of starting an OAuth flow that would fail (plan failsafe F1)."
    ),
    response_model=ProvidersResponse,
    responses=error_responses(500),
)
async def get_providers(request: Request) -> ProvidersResponse:
    return await service.provider_availability(request.app.state.settings, request.app.state.flags)
