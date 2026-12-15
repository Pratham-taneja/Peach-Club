"""Auth business logic. M1 holds provider availability; OAuth start/callback and sessions arrive in M5."""

from __future__ import annotations

from app.core.config import Settings
from app.core.flags import FlagSource
from app.modules.auth.schemas import ProvidersResponse, ProviderStatus


async def provider_availability(settings: Settings, flags: FlagSource) -> ProvidersResponse:
    """A platform is enabled only when it is configured *and* its kill switch is on."""
    current = await flags.get()
    return ProvidersResponse(
        signups_enabled=current.signups_enabled,
        instagram=ProviderStatus(enabled=settings.instagram_configured and current.instagram_enabled),
        youtube=ProviderStatus(enabled=settings.youtube_configured and current.youtube_enabled),
    )
