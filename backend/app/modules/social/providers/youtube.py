"""YouTube: Google OAuth, Data API v3 and Analytics API v2 (spec section 10.2).

Quota: one sync costs 3 Data API units (channel, playlist, videos). The Analytics API has its own quota, and its own
circuit breaker, so trouble with audience reports never blocks sign-in.
"""

from __future__ import annotations

import math
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import urlencode

from app.modules.social.metrics import (
    YouTubeVideo,
    latest_eligible,
    parse_iso8601_duration,
    summarize_youtube,
    with_percentages,
)
from app.modules.social.providers.base import (
    Account,
    ContentStats,
    DemographicSet,
    ErrorKind,
    Platform,
    Profile,
    ProviderError,
    TokenSet,
    as_count,
    as_datetime,
    as_dict,
    as_list,
    as_text,
    read_expiry,
    require_text,
    utc_now,
)
from app.modules.social.providers.demographics import collect_demographics
from app.modules.social.providers.http import ProviderHttp, Service, classify_status

AUTHORIZE_URL = "https://accounts.google.com/o/oauth2/v2/auth"
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - a URL, not a secret
REVOKE_URL = "https://oauth2.googleapis.com/revoke"
DATA_API = "https://www.googleapis.com/youtube/v3"
REPORTS_URL = "https://youtubeanalytics.googleapis.com/v2/reports"

REFRESH_BEFORE = timedelta(minutes=2)
MIN_VIDEO_AGE = timedelta(days=3)
MAX_VIDEOS = 15
# The spec asks for 30. The creator's own list also includes private, live and brand-new videos, which we drop, and
# 50 (the maximum) costs the same single quota unit.
PLAYLIST_PAGE = 50
ANALYTICS_DAYS = 90
ANALYTICS_LAG = timedelta(days=3)  # the newest days are still incomplete

_REASONS = {
    "youtubeSignupRequired": ErrorKind.NO_ACCOUNT,
    "quotaExceeded": ErrorKind.QUOTA_EXHAUSTED,
    "dailyLimitExceeded": ErrorKind.QUOTA_EXHAUSTED,
    "rateLimitExceeded": ErrorKind.RATE_LIMITED,
    "userRateLimitExceeded": ErrorKind.RATE_LIMITED,
    "accessNotConfigured": ErrorKind.MISCONFIGURED,  # the API isn't enabled in our Google Cloud project
}
_TOKEN_ERRORS = {
    "invalid_grant": ErrorKind.AUTH,  # revoked or expired
    # Our client id, secret or redirect URI is wrong. Google sends invalid_client with HTTP 401, which must not be
    # read as "this creator has to reconnect": it would disconnect every YouTube account at once.
    "invalid_client": ErrorKind.MISCONFIGURED,
    "unauthorized_client": ErrorKind.MISCONFIGURED,
    "deleted_client": ErrorKind.MISCONFIGURED,
    "redirect_uri_mismatch": ErrorKind.MISCONFIGURED,
}


def _classify_api(status: int, body: Mapping[str, Any]) -> tuple[ErrorKind, str | None]:
    errors = as_list(as_dict(body.get("error")).get("errors"))
    reason = as_text(as_dict(errors[0]).get("reason")) if errors else None
    return _REASONS.get(reason or "") or classify_status(status, body)[0], reason


def _classify_token(status: int, body: Mapping[str, Any]) -> tuple[ErrorKind, str | None]:
    reason = as_text(body.get("error"))
    kind = _TOKEN_ERRORS.get(reason or "") or classify_status(status, body)[0]
    return ErrorKind.MISCONFIGURED if kind is ErrorKind.AUTH and reason != "invalid_grant" else kind, reason


# Separate breakers: a used-up data quota must not block token refreshes, nor audience reports block either.
_TOKENS = Service(Platform.YOUTUBE, "youtube_oauth", _classify_token)
_REVOKE = Service(Platform.YOUTUBE, "youtube_revoke", _classify_token, any_answer=True)
_DATA = Service(Platform.YOUTUBE, "youtube", _classify_api)
_ANALYTICS = Service(Platform.YOUTUBE, "youtube_analytics", _classify_api)


@dataclass(frozen=True, slots=True)
class _Upload:
    id: str
    published_at: datetime
    video: YouTubeVideo


class YouTubeProvider:
    platform = Platform.YOUTUBE
    required_scopes: tuple[str, ...] = (
        "https://www.googleapis.com/auth/youtube.readonly",
        "https://www.googleapis.com/auth/yt-analytics.readonly",
    )
    issues_refresh_tokens = True

    def __init__(
        self,
        http: ProviderHttp,
        *,
        client_id: str,
        client_secret: str,
        redirect_uri: str,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._http = http
        self._client_id = client_id
        self._client_secret = client_secret
        self._redirect_uri = redirect_uri
        self._now = now

    # --- OAuth --------------------------------------------------------------------------------------------------

    def authorize_url(self, state: str, *, challenge: str | None = None, consent: bool = True) -> str:
        query = {
            "client_id": self._client_id,
            "redirect_uri": self._redirect_uri,
            "response_type": "code",
            "scope": " ".join(self.required_scopes),
            "access_type": "offline",
            # Google sends a refresh token only after its permissions page, so new accounts must see it.
            # Always choosing the account avoids logging in with the wrong one.
            "prompt": "select_account consent" if consent else "select_account",
            "include_granted_scopes": "true",
            "state": state,
        }
        if challenge is not None:
            query |= {"code_challenge": challenge, "code_challenge_method": "S256"}
        return f"{AUTHORIZE_URL}?{urlencode(query)}"

    async def exchange_code(self, code: str, *, verifier: str | None = None) -> TokenSet:
        """Without a refresh token if the creator skipped the permissions page (``consent=False``)."""
        form = {"grant_type": "authorization_code", "code": code, "redirect_uri": self._redirect_uri}
        if verifier is not None:
            form["code_verifier"] = verifier
        return await self._token_request(form, retry=False)  # a code works only once

    def needs_refresh(self, token_set: TokenSet) -> bool:
        return token_set.expires_at is None or token_set.expires_at - self._now() < REFRESH_BEFORE

    async def refresh(self, token_set: TokenSet) -> TokenSet:
        if token_set.refresh_token is None:
            raise ProviderError(self.platform, ErrorKind.AUTH, reason="no_refresh_token")
        form = {"grant_type": "refresh_token", "refresh_token": token_set.refresh_token}
        return await self._token_request(form, previous=token_set)

    async def revoke(self, token_set: TokenSet) -> bool:
        """Ends our access to the whole Google account, so also to any other channel of it."""
        try:
            await self._http.request(
                _REVOKE, "POST", REVOKE_URL, form={"token": token_set.refresh_token or token_set.access_token}
            )
        except ProviderError as error:
            if error.reason != "invalid_token":  # that means it ended before
                raise
        return True

    async def _token_request(
        self, form: dict[str, str], *, previous: TokenSet | None = None, retry: bool = True
    ) -> TokenSet:
        now = self._now()
        form |= {"client_id": self._client_id, "client_secret": self._client_secret}
        body = await self._http.request(_TOKENS, "POST", TOKEN_URL, form=form, retry=retry)
        scope = body.get("scope")
        return TokenSet(
            access_token=require_text(self.platform, body, "access_token"),
            expires_at=read_expiry(self.platform, body, now),
            # A refresh usually returns no new refresh token: the current one stays valid.
            refresh_token=as_text(body.get("refresh_token")) or (previous.refresh_token if previous else None),
            refreshed_at=now,
            scopes=tuple(scope.split()) if isinstance(scope, str) else (previous.scopes if previous else None),
        )

    # --- Data ---------------------------------------------------------------------------------------------------

    async def list_accounts(self, access_token: str) -> list[Account]:
        """Always one: the creator picks a channel on Google's own page, and the token works only for that one."""
        profile = await self._read_channel(access_token)
        return [Account(profile.platform_user_id, profile.username, profile)]

    async def fetch_profile(self, access_token: str, account_id: str) -> Profile:
        profile = await self._read_channel(access_token)
        if profile.platform_user_id != account_id:  # never save one channel's numbers under another
            raise ProviderError(self.platform, ErrorKind.AUTH, reason="different_channel")
        return profile

    async def _read_channel(self, access_token: str) -> Profile:
        body = await self._data("channels", access_token, part="snippet,statistics,contentDetails", mine="true")
        channels = as_list(body.get("items"))
        if not channels:
            raise ProviderError(self.platform, ErrorKind.NO_ACCOUNT)
        channel = as_dict(channels[0])
        snippet, statistics = as_dict(channel.get("snippet")), as_dict(channel.get("statistics"))
        thumbnails = as_dict(snippet.get("thumbnails"))
        avatars = (as_text(as_dict(thumbnails.get(size)).get("url")) for size in ("high", "medium", "default"))
        playlists = as_dict(as_dict(channel.get("contentDetails")).get("relatedPlaylists"))
        # Google still tells the owner a hidden subscriber count. Hidden from the public means hidden here too.
        hidden = statistics.get("hiddenSubscriberCount") is True
        return Profile(
            platform_user_id=require_text(self.platform, channel, "id"),
            username=as_text(snippet.get("customUrl")),
            display_name=as_text(snippet.get("title")),
            avatar_url=next((url for url in avatars if url), None),
            followers=None if hidden else as_count(statistics.get("subscriberCount")),
            content_count=as_count(statistics.get("videoCount")),
            uploads_playlist_id=as_text(playlists.get("uploads")),
        )

    async def fetch_content_stats(self, access_token: str, profile: Profile) -> ContentStats:
        ids = await self._upload_ids(access_token, profile.uploads_playlist_id)
        uploads: list[_Upload] = []
        if ids:
            body = await self._data(
                "videos", access_token, part="snippet,statistics,contentDetails,status", id=",".join(ids)
            )
            uploads = [upload for item in as_list(body.get("items")) if (upload := _read_upload(as_dict(item)))]
        chosen = latest_eligible(uploads, now=self._now(), min_age=MIN_VIDEO_AGE, limit=MAX_VIDEOS)
        return ContentStats(
            summary=summarize_youtube([upload.video for upload in chosen], profile.followers),
            raw={
                "videos": [
                    {
                        "id": upload.id,
                        "published_at": upload.published_at.isoformat(),
                        "duration_seconds": upload.video.duration_seconds,
                        "views": upload.video.views,
                        "likes": upload.video.likes,
                        "comments": upload.video.comments,
                    }
                    for upload in chosen
                ]
            },
        )

    async def _upload_ids(self, access_token: str, playlist_id: str | None) -> list[str]:
        if playlist_id is None:
            return []
        try:
            body = await self._data(
                "playlistItems",
                access_token,
                part="contentDetails",
                playlistId=playlist_id,
                maxResults=str(PLAYLIST_PAGE),
            )
        except ProviderError as error:
            if error.reason == "playlistNotFound":  # YouTube's answer for a channel that never uploaded
                return []
            raise
        details = (as_dict(as_dict(item).get("contentDetails")) for item in as_list(body.get("items")))
        return [video_id for detail in details if (video_id := as_text(detail.get("videoId")))]

    async def fetch_demographics(self, access_token: str, profile: Profile) -> list[DemographicSet]:
        return await collect_demographics(
            [lambda: self._age_and_gender(access_token), lambda: self._countries(access_token)]
        )

    async def _age_and_gender(self, access_token: str) -> list[DemographicSet]:
        rows = await self._report(access_token, metrics="viewerPercentage", dimensions="ageGroup,gender")
        cells = [(_age(str(age)), str(gender), share) for age, gender, share in rows]
        return [
            DemographicSet("viewers", "age", with_percentages((age, share) for age, _, share in cells)),
            DemographicSet("viewers", "gender", with_percentages((gender, share) for _, gender, share in cells)),
            DemographicSet(
                "viewers", "age_gender", with_percentages((f"{age}|{gender}", share) for age, gender, share in cells)
            ),
        ]

    async def _countries(self, access_token: str) -> list[DemographicSet]:
        # Percentages are of the views from these top 25 countries, not of all views (spec section 10.2).
        rows = await self._report(access_token, metrics="views", dimensions="country", sort="-views", maxResults="25")
        return [DemographicSet("viewers", "country", with_percentages((str(name), views) for name, views in rows))]

    async def _report(self, access_token: str, *, dimensions: str, **params: str) -> list[list[Any]]:
        """Rows of the dimensions, in order, followed by one metric. Malformed rows are dropped."""
        end = self._now().date() - ANALYTICS_LAG
        body = await self._http.request(
            _ANALYTICS,
            "GET",
            REPORTS_URL,
            token=access_token,
            params={
                "ids": "channel==MINE",
                "startDate": (end - timedelta(days=ANALYTICS_DAYS - 1)).isoformat(),
                "endDate": end.isoformat(),
                "dimensions": dimensions,
                **params,
            },
        )
        width = len(dimensions.split(",")) + 1
        rows = (as_list(row) for row in as_list(body.get("rows")))
        return [row for row in rows if len(row) == width and all(map(_is_name, row[:-1])) and _is_number(row[-1])]

    async def _data(self, resource: str, access_token: str, **params: str) -> dict[str, Any]:
        return await self._http.request(_DATA, "GET", f"{DATA_API}/{resource}", params=params, token=access_token)


def _read_upload(item: Mapping[str, Any]) -> _Upload | None:
    """A public, finished video, or ``None``. The creator's own token also lists private and unlisted ones."""
    snippet, statistics = as_dict(item.get("snippet")), as_dict(item.get("statistics"))
    video_id, published_at = as_text(item.get("id")), as_datetime(snippet.get("publishedAt"))
    # Both must be stated: if YouTube leaves one out, the video might be private or live, so it isn't used.
    finished = snippet.get("liveBroadcastContent") == "none"
    public = as_dict(item.get("status")).get("privacyStatus") == "public"
    if video_id is None or published_at is None or not finished or not public:
        return None
    return _Upload(
        id=video_id,
        published_at=published_at,
        video=YouTubeVideo(
            duration_seconds=parse_iso8601_duration(as_text(as_dict(item.get("contentDetails")).get("duration"))),
            views=as_count(statistics.get("viewCount")),
            likes=as_count(statistics.get("likeCount")),
            comments=as_count(statistics.get("commentCount")),
        ),
    )


def _is_name(value: object) -> bool:
    return isinstance(value, str) and bool(value.strip())


def _is_number(value: object) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool) and math.isfinite(value)


def _age(group: str) -> str:
    """``age18-24`` as ``18-24``, and the open-ended ``age65-`` as ``65+`` (the way Instagram writes it)."""
    age = group.removeprefix("age")
    return f"{age[:-1]}+" if age.endswith("-") else age
