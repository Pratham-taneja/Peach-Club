"""Social platforms behind one interface (spec section 10).

- ``base.py``: the :class:`SocialProvider` protocol, shared data types and :class:`ProviderError`
- ``http.py``: the only code that calls a platform (retries, timeouts, circuit breaker, safe errors)
- ``instagram.py``, ``youtube.py``: what is specific to each platform
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Callable
from contextlib import AsyncExitStack, asynccontextmanager

import structlog

from app.core.circuit_breaker import CircuitBreakers
from app.core.config import Settings
from app.modules.social.providers.base import Platform, SocialProvider
from app.modules.social.providers.http import ProviderHttp, create_http_client
from app.modules.social.providers.instagram import InstagramProvider
from app.modules.social.providers.youtube import YouTubeProvider

log = structlog.get_logger(__name__)


def build_providers(settings: Settings, connect: Callable[[], ProviderHttp]) -> dict[Platform, SocialProvider]:
    """The platforms whose credentials are set. The kill switches are checked separately, per request.

    ``connect`` is called once per platform, so each has its own connections.
    """
    for platform, missing in settings.partly_configured_platforms().items():
        log.warning("platform_partly_configured", platform=platform, missing=missing)
    providers: dict[Platform, SocialProvider] = {}
    if settings.ig_app_id and settings.ig_app_secret and settings.ig_config_id and settings.ig_redirect_uri:
        providers[Platform.INSTAGRAM] = InstagramProvider(
            connect(),
            app_id=settings.ig_app_id,
            app_secret=settings.ig_app_secret.get_secret_value(),
            config_id=settings.ig_config_id,
            redirect_uri=settings.ig_redirect_uri,
            graph_version=settings.ig_graph_version,
        )
    if settings.google_client_id and settings.google_client_secret and settings.google_redirect_uri:
        providers[Platform.YOUTUBE] = YouTubeProvider(
            connect(),
            client_id=settings.google_client_id,
            client_secret=settings.google_client_secret.get_secret_value(),
            redirect_uri=settings.google_redirect_uri,
        )
    return providers


@asynccontextmanager
async def open_providers(
    settings: Settings, breakers: CircuitBreakers
) -> AsyncIterator[dict[Platform, SocialProvider]]:
    """The configured providers for this process. Their connections are closed at the end."""
    async with AsyncExitStack() as cleanup:

        def connect() -> ProviderHttp:
            client = create_http_client()
            cleanup.push_async_callback(client.aclose)
            return ProviderHttp(client, breakers)

        yield build_providers(settings, connect)
