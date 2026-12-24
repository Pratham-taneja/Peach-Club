"""Who may sign up and with what: pure checks, no I/O (spec sections 7.2 and 7.3, decision D1)."""

from __future__ import annotations

import re
from collections.abc import Sequence

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.modules.creators.models import HANDLE_PATTERN, MAX_LANES
from app.modules.social.providers.base import Platform, Profile

_HANDLE = re.compile(HANDLE_PATTERN)


def check_handle(raw: str, settings: Settings) -> str:
    """The handle in its stored form (lowercase), or ``invalid_handle`` / ``handle_reserved``."""
    handle = raw.lower()
    if not _HANDLE.fullmatch(handle):
        raise AppError(
            ErrorCode.INVALID_HANDLE, "Handles are 3 to 30 letters, numbers or hyphens, with no hyphen at either end."
        )
    if handle in settings.reserved_handles:
        raise AppError(ErrorCode.HANDLE_RESERVED, "That handle is reserved. Please pick another.")
    return handle


def check_lanes(lanes: Sequence[str], settings: Settings) -> list[str]:
    picked = [lane.strip().lower() for lane in lanes]
    if not 1 <= len(picked) <= MAX_LANES or len(set(picked)) != len(picked) or not set(picked) <= set(settings.lanes):
        raise AppError(ErrorCode.INVALID_LANES, f"Pick 1 to {MAX_LANES} different lanes from the list.")
    return picked


def check_eligible(platform: Platform, profile: Profile, settings: Settings) -> None:
    """New accounts only. A creator who later drops below the minimum keeps their account (plan G8)."""
    if platform is Platform.YOUTUBE:
        if profile.followers is None:
            raise AppError(ErrorCode.YT_SUBSCRIBERS_HIDDEN, "Please make your subscriber count public first.")
        if profile.followers < settings.min_yt_subscribers:
            raise AppError(
                ErrorCode.BELOW_YT_THRESHOLD, f"You need at least {settings.min_yt_subscribers:,} subscribers."
            )
        return
    if profile.followers is None:  # Instagram always sends it: a broken answer, not a small account
        raise AppError(ErrorCode.CONNECT_FAILED, "Instagram didn't send your follower count. Please try again.")
    if profile.followers < settings.min_ig_followers:
        raise AppError(ErrorCode.BELOW_IG_THRESHOLD, f"You need at least {settings.min_ig_followers:,} followers.")
