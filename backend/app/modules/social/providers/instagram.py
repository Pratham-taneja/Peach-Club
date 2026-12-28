"""Instagram: "Instagram API with Unified Login", Professional accounts only (spec section 10.1).

- The creator signs in on facebook.com with Instagram or Facebook. A configuration in Meta's dashboard
  (``config_id``) says which permissions and accounts to ask for, so there is no ``scope`` here.
- The token belongs to the creator's business portfolio, covers every account shared, and doesn't expire. ``/me`` is
  therefore not the Instagram account: calls name the account's id, from ``list_accounts``.
- Data calls send the token in the ``Authorization`` header, plus a proof made with our app secret.
- Numbers are organic only (Meta leaves ads out) and can lag up to 48 hours.
"""

from __future__ import annotations

import asyncio
import hashlib
import hmac
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from functools import partial
from typing import Any
from urllib.parse import quote, urlencode
from zoneinfo import ZoneInfo

from app.modules.social.metrics import InstagramPost, latest_eligible, summarize_instagram, with_percentages
from app.modules.social.providers.base import (
    Account,
    ContentStats,
    DemographicSet,
    ErrorKind,
    MonthViews,
    Platform,
    Post,
    Profile,
    ProviderError,
    TokenSet,
    as_count,
    as_datetime,
    as_dict,
    as_link,
    as_list,
    as_text,
    as_title,
    read_expiry,
    require_text,
    utc_now,
)
from app.modules.social.providers.demographics import collect_demographics, collect_months
from app.modules.social.providers.http import ProviderHttp, Service, classify_status

LOGIN = "https://www.facebook.com"
GRAPH = "https://graph.facebook.com"

ACCOUNTS_PAGE = 100
MAX_ACCOUNT_PAGES = 10
MIN_POST_AGE = timedelta(hours=24)
MAX_POSTS = 12
MEDIA_PAGE = 30
PARALLEL_POSTS = 4
# Posts that may be left out because Meta answers with a server error: at most 2, and at most a quarter of those it
# doesn't refuse. Beyond that the rest would be misleading, so the sync fails and the last good snapshot stays.
MAX_BROKEN_POSTS = 2

PROFILE_FIELDS = "id,username,name,profile_picture_url,followers_count,media_count"
MEDIA_FIELDS = (
    "id,media_type,media_product_type,timestamp,like_count,comments_count,permalink,caption,media_url,thumbnail_url"
)
FORMATS = {"REELS", "FEED"}
META_DAYS = ZoneInfo("America/Los_Angeles")  # Meta's days, and so its months, start at midnight there
PICTURE_HOSTS = ("cdninstagram.com", "fbcdn.net")
MAX_VIEW_DAYS = timedelta(days=15)  # per question: Meta refuses long ranges, and half a month is always allowed
POST_METRICS = "views,reach,saved,shares,total_interactions"
FALLBACK_POST_METRICS = "reach,saved,total_interactions"  # some post types refuse views or shares
AUDIENCES = {"follower_demographics": "followers", "engaged_audience_demographics": "engaged"}
BREAKDOWNS = ("country", "city", "age", "gender")  # country first: cities need its total

_USER_RATE_LIMITS = frozenset({17, 32, 613, *range(80000, 80015)})
WRONG_REDIRECT_SUBCODE = 36008
NOT_VISIBLE = "meta_100_33"  # "Object does not exist, cannot be loaded due to missing permissions, ..."


def _classify(status: int, body: Mapping[str, Any]) -> tuple[ErrorKind, str | None]:
    """Meta reports what went wrong in ``error.code``; the HTTP status is often just 400."""
    error = as_dict(body.get("error"))
    code = as_count(error.get("code"))
    subcode = as_count(error.get("error_subcode"))
    reason = None if code is None else f"meta_{code}" if subcode is None else f"meta_{code}_{subcode}"
    if "appsecret_proof" in str(error.get("message")):
        return ErrorKind.MISCONFIGURED, "wrong_app_secret"
    if code in {102, 190}:  # the token ended or was revoked
        return ErrorKind.AUTH, reason
    if code == 4:  # the limit of our whole app
        return ErrorKind.QUOTA_EXHAUSTED, reason
    if code in _USER_RATE_LIMITS:
        return ErrorKind.RATE_LIMITED, reason
    if code in {1, 2} or error.get("is_transient") is True:  # "possibly a temporary issue", "temporary issue"
        return ErrorKind.UNAVAILABLE, reason
    return classify_status(status, body)[0], reason


def _classify_exchange(status: int, body: Mapping[str, Any]) -> tuple[ErrorKind, str | None]:
    """Exchanging a code also fails when our own settings are wrong. That isn't the creator's doing."""
    kind, reason = _classify(status, body)
    error = as_dict(body.get("error"))
    ours = (
        as_count(error.get("code")) in {101, 191}  # wrong app id, unregistered return address
        or error.get("error_subcode") == WRONG_REDIRECT_SUBCODE
        or "client secret" in str(error.get("message"))
    )
    # A wrong client secret has code 1, like temporary trouble, so the kind can't tell them apart.
    temporary = status >= 500 or error.get("is_transient") is True
    return (ErrorKind.MISCONFIGURED if ours and not temporary else kind), reason


_INSTAGRAM = Service(Platform.INSTAGRAM, "instagram", _classify)
# Its own breaker: trouble with data calls can't block these.
_TOKENS = Service(Platform.INSTAGRAM, "instagram_oauth", _classify_exchange)


@dataclass(frozen=True, slots=True)
class _Media:
    id: str
    published_at: datetime
    format: str
    likes: int | None
    comments: int | None
    title: str | None = None
    url: str | None = None
    image_url: str | None = None


class InstagramProvider:
    platform = Platform.INSTAGRAM
    # What the configuration in Meta's dashboard must ask for, and nothing more (privacy policy, sections 1 and 3).
    required_scopes: tuple[str, ...] = ("instagram_basic", "instagram_manage_insights")
    issues_refresh_tokens = False

    def __init__(
        self,
        http: ProviderHttp,
        *,
        app_id: str,
        app_secret: str,
        config_id: str,
        redirect_uri: str,
        graph_version: str,
        now: Callable[[], datetime] = utc_now,
    ) -> None:
        self._http = http
        self._app_id = app_id
        self._app_secret = app_secret
        self._config_id = config_id
        self._redirect_uri = redirect_uri
        self._login_url = f"{LOGIN}/{graph_version}/dialog/oauth"
        self._base = f"{GRAPH}/{graph_version}"
        self._now = now

    # --- OAuth --------------------------------------------------------------------------------------------------

    def authorize_url(self, state: str, *, challenge: str | None = None, consent: bool = True) -> str:
        # Meta documents neither PKCE for this login nor a way to skip its own pages: both options are unused.
        query = {
            "client_id": self._app_id,
            "config_id": self._config_id,
            "redirect_uri": self._redirect_uri,
            "response_type": "code",
            "override_default_response_type": "true",  # part of the link Meta generates for our configuration
            "prompt": "login",  # else someone logged in to Facebook never sees the Instagram option
            "state": state,
        }
        return f"{self._login_url}?{urlencode(query)}"

    async def exchange_code(self, code: str, *, verifier: str | None = None) -> TokenSet:
        # Meta's examples put these in the address, where they could end up in logs. It reads the body just as well.
        form = {
            "client_id": self._app_id,
            "client_secret": self._app_secret,
            "redirect_uri": self._redirect_uri,
            "code": code,
        }
        now = self._now()
        # A code works only once, so this call is never repeated.
        body = await self._http.request(_TOKENS, "POST", f"{self._base}/oauth/access_token", form=form, retry=False)
        return TokenSet(
            access_token=require_text(self.platform, body, "access_token"),
            # Our configuration says "never", which Meta reports by leaving this out.
            expires_at=read_expiry(self.platform, body, now) if body.get("expires_in") else None,
            refreshed_at=now,
        )  # no scopes: Meta doesn't list them. The creator grants all of the configuration's or none.

    def needs_refresh(self, token_set: TokenSet) -> bool:
        """Only once it has expired, which happens if the configuration in Meta's dashboard sets an expiry."""
        return token_set.expires_at is not None and token_set.expires_at <= self._now()

    async def refresh(self, token_set: TokenSet) -> TokenSet:
        # Meta can renew these, but only for apps that may also manage the creator's whole business portfolio
        # (business_management). We don't ask for that: the creator reconnects instead.
        raise ProviderError(self.platform, ErrorKind.AUTH, reason="token_expired")

    async def revoke(self, token_set: TokenSet) -> bool:
        """Meta has no documented way to do this for Unified login: the creator removes us in Instagram's settings."""
        return False

    # --- Data ---------------------------------------------------------------------------------------------------

    async def list_accounts(self, access_token: str) -> list[Account]:
        found: dict[str, Account] = {}
        page = {"fields": "id,username", "limit": str(ACCOUNTS_PAGE)}
        for _ in range(MAX_ACCOUNT_PAGES):
            body = await self._get("me/assigned_instagram_accounts", access_token, **page)
            for item in map(as_dict, as_list(body.get("data"))):
                account_id = as_text(item.get("id"))
                if account_id is not None and account_id.isdigit():
                    found[account_id] = Account(account_id, as_text(item.get("username")))
            paging = as_dict(body.get("paging"))
            after = as_text(as_dict(paging.get("cursors")).get("after"))
            if after is None or not paging.get("next"):  # Meta's "next" address holds the token: use the cursor
                break
            page["after"] = after
        if not found:
            raise ProviderError(self.platform, ErrorKind.NO_ACCOUNT)
        return list(found.values())

    async def fetch_profile(self, access_token: str, account_id: str) -> Profile:
        try:
            body = await self._get(quote(account_id, safe=""), access_token, fields=PROFILE_FIELDS)
        except ProviderError as error:
            if error.reason != NOT_VISIBLE:
                raise
            # The token works but no longer covers this account, so only connecting again helps.
            raise ProviderError(
                self.platform, ErrorKind.AUTH, status_code=error.status_code, reason=NOT_VISIBLE
            ) from None
        require_text(self.platform, body, "id")  # always sent: without it this isn't a profile
        return Profile(
            platform_user_id=account_id,
            username=as_text(body.get("username")),
            display_name=as_text(body.get("name")),
            avatar_url=as_text(body.get("profile_picture_url")),
            followers=as_count(body.get("followers_count")),
            content_count=as_count(body.get("media_count")),
        )

    async def fetch_content_stats(self, access_token: str, profile: Profile) -> ContentStats:
        account = quote(profile.platform_user_id, safe="")
        body = await self._get(f"{account}/media", access_token, fields=MEDIA_FIELDS, limit=str(MEDIA_PAGE))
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
            posts=[
                Post(
                    id=entry.id,
                    published_at=entry.published_at,
                    format=entry.format if entry.format in FORMATS else None,  # e.g. IGTV, on old posts
                    title=entry.title,
                    url=entry.url,
                    image_url=entry.image_url,
                    views=post.views,
                    likes=entry.likes,
                    comments=entry.comments,
                )
                for entry, post in posts
            ],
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
            # Meta answered about this post, if only to say "try later", often as a 400. No answer at all (a timeout,
            # an open circuit) concerns every post.
            answered = error.kind is ErrorKind.UNAVAILABLE and (error.status_code or 0) >= 400
            if error.kind is ErrorKind.REJECTED or answered:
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

    async def fetch_monthly_views(self, access_token: str, profile: Profile) -> list[MonthViews]:
        """This month so far and last month, which Meta may still correct. Older ones were saved by earlier syncs."""
        now = self._now().astimezone(META_DAYS)
        this = now.replace(day=1, hour=0, minute=0, second=0, microsecond=0)
        last = (this - timedelta(days=1)).replace(day=1)
        account = profile.platform_user_id
        return await collect_months(
            [
                partial(self._month, access_token, account, last, this),
                partial(self._month, access_token, account, this, now),
            ]
        )

    async def _month(self, access_token: str, user_id: str, start: datetime, end: datetime) -> list[MonthViews]:
        """The whole month or nothing: a part left out would look like a drop in views."""
        total, since = 0, start
        while int(since.timestamp()) < int(end.timestamp()):
            until = min(since + MAX_VIEW_DAYS, end)
            body = await self._get(
                f"{quote(user_id, safe='')}/insights",
                access_token,
                metric="views",
                period="day",
                metric_type="total_value",
                since=str(int(since.timestamp())),
                until=str(int(until.timestamp()) - 1),  # both ends count
            )
            views = _insight_values(body).get("views")
            if views is None:
                return []
            total, since = total + views, until
        return [MonthViews(date(start.year, start.month, 1), total)] if since > start else []

    async def _get(self, path: str, access_token: str, **params: str) -> dict[str, Any]:
        # With "Require App Secret" switched on in Meta's dashboard, a stolen token is useless without our secret.
        proof = hmac.new(self._app_secret.encode(), access_token.encode(), hashlib.sha256).hexdigest()
        signed = params | {"appsecret_proof": proof}
        return await self._http.request(_INSTAGRAM, "GET", f"{self._base}/{path}", params=signed, token=access_token)


def _read_media(item: Mapping[str, Any]) -> _Media | None:
    media_id, published_at = as_text(item.get("id")), as_datetime(item.get("timestamp"))
    kind = as_text(item.get("media_product_type")) or "FEED"
    if media_id is None or not media_id.isdigit() or published_at is None or kind in {"AD", "STORY"}:
        return None
    # A video's own address is the video, not a picture.
    video = item.get("media_type") == "VIDEO"
    return _Media(
        media_id,
        published_at,
        kind,
        as_count(item.get("like_count")),
        as_count(item.get("comments_count")),
        title=as_title(item.get("caption")),
        url=as_link(item.get("permalink"), "instagram.com"),
        image_url=as_link(item.get("thumbnail_url" if video else "media_url"), *PICTURE_HOSTS),
    )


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
