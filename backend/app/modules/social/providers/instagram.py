"""Instagram: "Instagram API with Instagram Login", Professional accounts only (spec section 10.1).

Data calls send the token in the ``Authorization`` header. Only Meta's two token endpoints need it in the URL.
Numbers are organic only (Meta leaves ads out) and can lag up to 48 hours.
"""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime, timedelta
from functools import partial
from typing import Any
from urllib.parse import quote, urlencode

from app.modules.social.metrics import InstagramPost, latest_eligible, summarize_instagram, with_percentages
from app.modules.social.providers.base import (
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

AUTHORIZE_URL = "https://www.instagram.com/oauth/authorize"
CODE_URL = "https://api.instagram.com/oauth/access_token"
GRAPH = "https://graph.instagram.com"

REFRESH_BEFORE = timedelta(days=10)
MIN_TOKEN_AGE = timedelta(hours=24)  # Meta refuses to refresh a younger token
MIN_POST_AGE = timedelta(hours=24)
MAX_POSTS = 12
MEDIA_PAGE = 30
PARALLEL_POSTS = 4
# Posts that may be left out because Meta answers with a server error: at most 2, and at most a quarter of those it
# doesn't refuse. Beyond that the rest would be misleading, so the sync fails and the last good snapshot stays.
MAX_BROKEN_POSTS = 2

PROFILE_FIELDS = "user_id,username,name,account_type,profile_picture_url,followers_count,follows_count,media_count"
MEDIA_FIELDS = "id,media_type,media_product_type,timestamp,like_count,comments_count,permalink"
POST_METRICS = "views,reach,saved,shares,total_interactions"
FALLBACK_POST_METRICS = "reach,saved,total_interactions"  # some post types refuse views or shares
AUDIENCES = {"follower_demographics": "followers", "engaged_audience_demographics": "engaged"}
BREAKDOWNS = ("country", "city", "age", "gender")  # country first: cities need its total

_USER_RATE_LIMITS = frozenset({17, 32, 613, *range(80000, 80015)})


def _classify(status: int, body: Mapping[str, Any]) -> tuple[ErrorKind, str | None]:
    """Meta reports what went wrong in ``error.code``; the HTTP status is often just 400."""
    error = as_dict(body.get("error"))
    code = as_count(error.get("code"))
    reason = None if code is None else f"meta_{code}"
    if code == 190:
        return ErrorKind.AUTH, reason
    if code == 4:  # the limit of our whole app
        return ErrorKind.QUOTA_EXHAUSTED, reason
    if code in _USER_RATE_LIMITS:
        return ErrorKind.RATE_LIMITED, reason
    if code == 2 or error.get("is_transient") is True:
        return ErrorKind.UNAVAILABLE, reason
    if body.get("error_message") == "Invalid platform app":  # sign-in endpoint: our app id is wrong
        return ErrorKind.MISCONFIGURED, "invalid_platform_app"
    return classify_status(status, body)[0], reason


_INSTAGRAM = Service(Platform.INSTAGRAM, "instagram", _classify)
_TOKENS = Service(Platform.INSTAGRAM, "instagram_oauth", _classify)  # its own breaker: data trouble can't block these


@dataclass(frozen=True, slots=True)
class _Media:
    id: str
    published_at: datetime
    format: str
    likes: int | None
    comments: int | None


class InstagramProvider:
    platform = Platform.INSTAGRAM
    required_scopes: tuple[str, ...] = ("instagram_business_basic", "instagram_business_manage_insights")

    def __init__(
        self,
        http: ProviderHttp,
        *,
        app_id: str,
        app_secret: str,
        redirect_uri: str,
        graph_version: str,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._http = http
        self._app_id = app_id
        self._app_secret = app_secret
        self._redirect_uri = redirect_uri
        self._base = f"{GRAPH}/{graph_version}"
        self._now = now

    # --- OAuth --------------------------------------------------------------------------------------------------

    def authorize_url(self, state: str) -> str:
        query = {
            "client_id": self._app_id,
            "redirect_uri": self._redirect_uri,
            "response_type": "code",
            "scope": ",".join(self.required_scopes),
            "state": state,
        }
        return f"{AUTHORIZE_URL}?{urlencode(query)}"

    async def exchange_code(self, code: str) -> TokenSet:
        """Code -> 1-hour token -> 60-day token. Only the last one is returned."""
        form = {
            "client_id": self._app_id,
            "client_secret": self._app_secret,
            "grant_type": "authorization_code",
            "redirect_uri": self._redirect_uri,
            "code": code.removesuffix("#_"),  # Instagram appends this to the redirect; it isn't part of the code
        }
        # A code works only once, so this call is never repeated.
        body = _unwrap(await self._http.request(_TOKENS, "POST", CODE_URL, form=form, retry=False))
        short_lived = require_text(self.platform, body, "access_token")
        params = {"grant_type": "ig_exchange_token", "client_secret": self._app_secret, "access_token": short_lived}
        return await self._long_lived("access_token", params, scopes=_scopes(body.get("permissions")))

    def needs_refresh(self, token_set: TokenSet) -> bool:
        now = self._now()
        old_enough = token_set.refreshed_at is None or now - token_set.refreshed_at > MIN_TOKEN_AGE
        return old_enough and token_set.expires_at - now < REFRESH_BEFORE

    async def refresh(self, token_set: TokenSet) -> TokenSet:
        if token_set.expires_at <= self._now():
            raise ProviderError(self.platform, ErrorKind.AUTH, reason="token_expired")  # can't be refreshed any more
        params = {"grant_type": "ig_refresh_token", "access_token": token_set.access_token}
        return await self._long_lived("refresh_access_token", params, scopes=token_set.scopes)

    async def _long_lived(self, path: str, params: dict[str, str], *, scopes: tuple[str, ...] | None) -> TokenSet:
        now = self._now()
        body = await self._http.request(_TOKENS, "GET", f"{GRAPH}/{path}", params=params)
        return TokenSet(
            access_token=require_text(self.platform, body, "access_token"),
            expires_at=read_expiry(self.platform, body, now),
            refreshed_at=now,
            scopes=scopes,
        )

    # --- Data ---------------------------------------------------------------------------------------------------

    async def fetch_profile(self, access_token: str) -> Profile:
        me = _unwrap(await self._get("me", access_token, fields=PROFILE_FIELDS))
        return Profile(
            platform_user_id=require_text(self.platform, me, "user_id"),  # "id" is only valid within our app
            username=as_text(me.get("username")),
            display_name=as_text(me.get("name")),
            avatar_url=as_text(me.get("profile_picture_url")),
            followers=as_count(me.get("followers_count")),
            content_count=as_count(me.get("media_count")),
            account_type=as_text(me.get("account_type")),
        )

    async def fetch_content_stats(self, access_token: str, profile: Profile) -> ContentStats:
        body = await self._get("me/media", access_token, fields=MEDIA_FIELDS, limit=str(MEDIA_PAGE))
        media = [entry for item in as_list(body.get("data")) if (entry := _read_media(as_dict(item)))]
        chosen = latest_eligible(media, now=self._now(), min_age=MIN_POST_AGE, limit=MAX_POSTS)
        posts = await self._read_posts(access_token, chosen)
        return ContentStats(
            summary=summarize_instagram([post for _, post in posts], profile.followers),
            raw={
                "posts": [
                    {
                        "id": entry.id,
                        "published_at": entry.published_at.isoformat(),
                        "format": post.format,
                        "views": post.views,
                        "reach": post.reach,
                        "interactions": post.interactions,
                    }
                    for entry, post in posts
                ]
            },
        )

    async def _read_posts(self, access_token: str, media: list[_Media]) -> list[tuple[_Media, InstagramPost]]:
        """Insights of each post, a few at a time. Posts without insights are left out."""
        slots = asyncio.Semaphore(PARALLEL_POSTS)
        broken: list[ProviderError] = []

        async def read(entry: _Media) -> InstagramPost | ProviderError:
            async with slots:
                result = await self._read_post(access_token, entry)
            if isinstance(result, ProviderError) and result.transient:
                broken.append(result)
                if len(broken) > MAX_BROKEN_POSTS:
                    raise result  # the sync can't succeed any more: cancel the remaining calls
            return result

        failure: ProviderError | None = None
        tasks: list[asyncio.Task[InstagramPost | ProviderError]] = []
        try:
            async with asyncio.TaskGroup() as group:  # the first error cancels the other calls
                tasks = [group.create_task(read(entry)) for entry in media]
        except* ProviderError as errors:
            failure = next(error for error in errors.exceptions if isinstance(error, ProviderError))
        if failure is not None:
            raise failure
        results = [task.result() for task in tasks]
        refused = sum(isinstance(result, ProviderError) and not result.transient for result in results)
        if len(broken) > (len(results) - refused) // 4:
            raise broken[0]
        return [
            (entry, result) for entry, result in zip(media, results, strict=True) if isinstance(result, InstagramPost)
        ]

    async def _read_post(self, access_token: str, entry: _Media) -> InstagramPost | ProviderError:
        """The post, or the error if only this post is affected. Errors that affect every post are raised."""
        try:
            try:
                body = await self._post_insights(access_token, entry, POST_METRICS)
            except ProviderError as error:
                # Only when Meta refuses the metrics. After a server error, asking for less could succeed and save
                # a popular Reel without its views.
                if error.kind is not ErrorKind.REJECTED:
                    raise
                body = await self._post_insights(access_token, entry, FALLBACK_POST_METRICS)
        except ProviderError as error:
            server_error = error.kind is ErrorKind.UNAVAILABLE and (error.status_code or 0) >= 500
            if error.kind is ErrorKind.REJECTED or server_error:
                return error
            raise
        return _to_post(entry, _insight_values(body))

    async def _post_insights(self, access_token: str, entry: _Media, metrics: str) -> dict[str, Any]:
        return await self._get(f"{quote(entry.id, safe='')}/insights", access_token, metric=metrics)

    async def fetch_demographics(self, access_token: str, profile: Profile) -> list[DemographicSet]:
        country_totals: dict[str, float] = {}
        return await collect_demographics(
            partial(self._breakdown, access_token, profile.platform_user_id, metric, breakdown, country_totals)
            for metric in AUDIENCES
            for breakdown in BREAKDOWNS
        )

    async def _breakdown(
        self, access_token: str, user_id: str, metric: str, breakdown: str, country_totals: dict[str, float]
    ) -> list[DemographicSet]:
        # Only the top 45 cities are listed. Shares of just those would read far too high for a spread-out audience,
        # so cities are measured against everyone whose country is known, or left out if that isn't known.
        if breakdown == "city" and not country_totals.get(metric):
            return []
        body = await self._get(
            f"{quote(user_id, safe='')}/insights",
            access_token,
            metric=metric,
            period="lifetime",
            timeframe="this_month",
            breakdown=breakdown,
            metric_type="total_value",
        )
        rows = _breakdown_rows(body)
        if breakdown == "country":
            country_totals[metric] = sum(value for _, value in rows)
        total = country_totals.get(metric) if breakdown == "city" else None
        return [DemographicSet(AUDIENCES[metric], breakdown, with_percentages(rows, total=total))]

    async def _get(self, path: str, access_token: str, **params: str) -> dict[str, Any]:
        return await self._http.request(_INSTAGRAM, "GET", f"{self._base}/{path}", params=params, token=access_token)


def _unwrap(body: Mapping[str, Any]) -> Mapping[str, Any]:
    """Some answers come as ``{"data": [{...}]}``, others as the plain object."""
    data = as_list(body.get("data"))
    return as_dict(data[0]) if data else body


def _scopes(permissions: object) -> tuple[str, ...] | None:
    if not isinstance(permissions, str | list):
        return None  # Instagram didn't say
    names = permissions.split(",") if isinstance(permissions, str) else permissions
    return tuple(name.strip() for name in names if isinstance(name, str) and name.strip())


def _read_media(item: Mapping[str, Any]) -> _Media | None:
    media_id, published_at = as_text(item.get("id")), as_datetime(item.get("timestamp"))
    kind = as_text(item.get("media_product_type")) or "FEED"
    if media_id is None or not media_id.isdigit() or published_at is None or kind in {"AD", "STORY"}:
        return None
    return _Media(media_id, published_at, kind, as_count(item.get("like_count")), as_count(item.get("comments_count")))


def _insight_values(body: Mapping[str, Any]) -> dict[str, int | None]:
    """Metric name -> value, which Meta puts in ``values[0].value`` or ``total_value.value``."""
    found: dict[str, int | None] = {}
    for metric in map(as_dict, as_list(body.get("data"))):
        values = as_list(metric.get("values"))
        value = as_count(as_dict(values[0]).get("value")) if values else None
        found[str(metric.get("name"))] = (
            value if value is not None else as_count(as_dict(metric.get("total_value")).get("value"))
        )
    return found


def _to_post(entry: _Media, values: Mapping[str, int | None]) -> InstagramPost:
    interactions = values.get("total_interactions")
    if interactions is None:
        # Without Meta's total, add it up, but only from all four parts: with one missing (hidden likes, or shares
        # that this kind of post doesn't report) the sum would be too low, so it stays unknown.
        parts = (entry.likes, entry.comments, values.get("saved"), values.get("shares"))
        known = [part for part in parts if part is not None]
        interactions = sum(known) if len(known) == len(parts) else None
    return InstagramPost(entry.format, values.get("views"), values.get("reach"), interactions)


def _breakdown_rows(body: Mapping[str, Any]) -> list[tuple[str, float]]:
    data = as_list(body.get("data"))
    breakdowns = as_list(as_dict(as_dict(data[0]).get("total_value")).get("breakdowns")) if data else []
    if not breakdowns:
        return []
    names = as_list(as_dict(breakdowns[0]).get("dimension_keys"))
    rows: list[tuple[str, float]] = []
    for result in map(as_dict, as_list(as_dict(breakdowns[0]).get("results"))):
        labels, value = as_list(result.get("dimension_values")), as_count(result.get("value"))
        if len(names) == len(labels):
            # Meta may put the timeframe in front: ["THIS_MONTH", "IN"]. It isn't part of the audience.
            labels = [label for name, label in zip(names, labels, strict=True) if name != "timeframe"]
        if labels and value is not None:
            rows.append(("|".join(map(str, labels)), value))
    return rows
