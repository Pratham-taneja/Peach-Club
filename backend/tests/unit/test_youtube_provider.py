"""YouTube provider against fake Google responses (spec section 10.2)."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx

from app.core.circuit_breaker import CircuitBreakers
from app.modules.social.providers.base import Account, ErrorKind, Profile, ProviderError, TokenSet
from app.modules.social.providers.http import ProviderHttp, create_http_client
from app.modules.social.providers.youtube import YouTubeProvider
from tests.provider_support import NOW, fixture, no_sleep

TOKEN_URL = "https://oauth2.googleapis.com/token"
API = "https://www.googleapis.com/youtube/v3"
REPORTS = "https://youtubeanalytics.googleapis.com/v2/reports"
SCOPES = "https://www.googleapis.com/auth/youtube.readonly https://www.googleapis.com/auth/yt-analytics.readonly"
CHANNEL = "UCfakeChannel01"
PROFILE = Profile(CHANNEL, followers=84_500, uploads_playlist_id="UUfakeChannel01")


@pytest.fixture
async def provider() -> AsyncIterator[YouTubeProvider]:
    async with create_http_client() as client:
        yield YouTubeProvider(
            ProviderHttp(client, CircuitBreakers(None), sleep=no_sleep),
            client_id="client-id",
            client_secret="client-secret",
            redirect_uri="https://api.example/callback?x=1",
            now=lambda: NOW,
        )


def google_error(status: int, reason: str) -> httpx.Response:
    return httpx.Response(status, json={"error": {"code": status, "errors": [{"reason": reason}]}})


def token_set(**overrides: Any) -> TokenSet:
    return TokenSet(**({"access_token": "old", "refresh_token": "keep", "expires_at": NOW} | overrides))


# --- Sign-in ----------------------------------------------------------------------------------------------------


def test_authorize_url_asks_for_offline_access_and_escapes_values(provider: YouTubeProvider) -> None:
    url = urlsplit(provider.authorize_url("st&te="))
    assert f"{url.scheme}://{url.netloc}{url.path}" == "https://accounts.google.com/o/oauth2/v2/auth"
    assert {key: values[0] for key, values in parse_qs(url.query).items()} == {
        "client_id": "client-id",
        "redirect_uri": "https://api.example/callback?x=1",
        "response_type": "code",
        "scope": SCOPES,
        "access_type": "offline",
        "prompt": "select_account consent",
        "include_granted_scopes": "true",
        "state": "st&te=",
    }


def test_a_returning_creator_skips_the_permissions_page(provider: YouTubeProvider) -> None:
    assert parse_qs(urlsplit(provider.authorize_url("s", consent=False)).query)["prompt"] == ["select_account"]


@respx.mock
async def test_pkce_proof_is_sent_with_the_code(provider: YouTubeProvider) -> None:
    query = parse_qs(urlsplit(provider.authorize_url("s", challenge="abc")).query)
    assert (query["code_challenge"], query["code_challenge_method"]) == (["abc"], ["S256"])
    route = respx.post(TOKEN_URL).respond(json={"access_token": "a", "expires_in": 3599})
    tokens = await provider.exchange_code("c", verifier="proof")
    assert parse_qs(route.calls.last.request.content.decode())["code_verifier"] == ["proof"]
    assert tokens.refresh_token is None  # normal when the permissions page was skipped; sign-in decides


@respx.mock
async def test_exchange_code(provider: YouTubeProvider) -> None:
    route = respx.post(TOKEN_URL).respond(
        json={"access_token": "a", "refresh_token": "r", "expires_in": 3599, "scope": SCOPES, "token_type": "Bearer"}
    )
    tokens = await provider.exchange_code("4/code")
    assert tokens == TokenSet(
        access_token="a",
        refresh_token="r",
        expires_at=NOW + timedelta(seconds=3599),
        refreshed_at=NOW,
        scopes=tuple(SCOPES.split()),
    )
    assert parse_qs(route.calls.last.request.content.decode())["code"] == ["4/code"]
    assert "client-secret" not in str(route.calls.last.request.url)


@respx.mock
async def test_exchange_is_tried_once_because_a_code_works_once(provider: YouTubeProvider) -> None:
    route = respx.post(TOKEN_URL).respond(503)
    with pytest.raises(ProviderError):
        await provider.exchange_code("c")
    assert route.call_count == 1


@respx.mock
@pytest.mark.parametrize(
    "body",
    [
        {"refresh_token": "r", "expires_in": 3599},
        {"access_token": "a", "refresh_token": "r"},
        {"access_token": "a", "refresh_token": "r", "expires_in": 0},
    ],
)
async def test_incomplete_token_answers_are_refused(provider: YouTubeProvider, body: dict[str, Any]) -> None:
    respx.post(TOKEN_URL).respond(json=body)
    with pytest.raises(ProviderError) as caught:
        await provider.exchange_code("c")
    assert caught.value.kind is ErrorKind.BAD_RESPONSE


@respx.mock
@pytest.mark.parametrize(
    ("status", "code", "kind"),
    [
        (400, "invalid_grant", ErrorKind.AUTH),
        (401, "invalid_client", ErrorKind.MISCONFIGURED),  # our secret is wrong: must NOT disconnect every creator
        (400, "redirect_uri_mismatch", ErrorKind.MISCONFIGURED),
        (400, "invalid_request", ErrorKind.REJECTED),
    ],
)
async def test_token_errors(provider: YouTubeProvider, status: int, code: str, kind: ErrorKind) -> None:
    respx.post(TOKEN_URL).respond(status, json={"error": code, "error_description": "words"})
    with pytest.raises(ProviderError) as caught:
        await provider.refresh(token_set())
    assert (caught.value.kind, caught.value.reason) == (kind, code)


@respx.mock
async def test_refresh_keeps_the_old_refresh_token_when_google_sends_none(provider: YouTubeProvider) -> None:
    respx.post(TOKEN_URL).respond(json={"access_token": "new", "expires_in": 3599})
    tokens = await provider.refresh(token_set(scopes=("s",)))
    assert (tokens.access_token, tokens.refresh_token, tokens.scopes) == ("new", "keep", ("s",))


@respx.mock
async def test_refresh_uses_a_rotated_refresh_token(provider: YouTubeProvider) -> None:
    respx.post(TOKEN_URL).respond(json={"access_token": "new", "refresh_token": "rotated", "expires_in": 3599})
    assert (await provider.refresh(token_set())).refresh_token == "rotated"


async def test_refresh_without_a_refresh_token_means_reconnect(provider: YouTubeProvider) -> None:
    with pytest.raises(ProviderError) as caught:
        await provider.refresh(token_set(refresh_token=None))
    assert caught.value.auth_error


@pytest.mark.parametrize(("seconds", "due"), [(121, False), (119, True), (-10, True)])
def test_needs_refresh_two_minutes_before_expiry(provider: YouTubeProvider, seconds: int, due: bool) -> None:
    assert provider.needs_refresh(token_set(expires_at=NOW + timedelta(seconds=seconds))) is due


@respx.mock
@pytest.mark.parametrize("answer", [{"json": {}}, {"text": ""}])
async def test_revoking_sends_the_refresh_token(provider: YouTubeProvider, answer: dict[str, Any]) -> None:
    route = respx.post("https://oauth2.googleapis.com/revoke").respond(**answer)
    assert await provider.revoke(token_set())
    assert route.calls.last.request.content == b"token=keep"


@respx.mock
async def test_revoking_access_that_ended_before_is_fine(provider: YouTubeProvider) -> None:
    respx.post("https://oauth2.googleapis.com/revoke").respond(400, json={"error": "invalid_token"})
    assert await provider.revoke(token_set())


@respx.mock
async def test_a_failed_revoke_is_reported(provider: YouTubeProvider) -> None:
    respx.post("https://oauth2.googleapis.com/revoke").respond(503)
    with pytest.raises(ProviderError):
        await provider.revoke(token_set())


# --- Profile ----------------------------------------------------------------------------------------------------


@respx.mock
async def test_profile(provider: YouTubeProvider) -> None:
    route = respx.get(f"{API}/channels").respond(json=fixture("youtube/channels"))
    assert await provider.fetch_profile("tok", CHANNEL) == Profile(
        platform_user_id="UCfakeChannel01",
        username="@fakecreator",
        display_name="Fake Creator",
        avatar_url="https://yt3.ggpht.com/fake=s800",
        followers=84_500,
        content_count=212,
        lifetime_views=9_000_000,
        uploads_playlist_id="UUfakeChannel01",
    )
    request = route.calls.last.request
    assert request.headers["authorization"] == "Bearer tok"
    assert "tok" not in str(request.url)


@respx.mock
async def test_hidden_subscribers_are_unknown_even_if_google_sends_the_number(provider: YouTubeProvider) -> None:
    body = fixture("youtube/channels")
    body["items"][0]["statistics"]["hiddenSubscriberCount"] = True
    respx.get(f"{API}/channels").respond(json=body)
    assert (await provider.fetch_profile("tok", CHANNEL)).followers is None


@respx.mock
@pytest.mark.parametrize(
    "response",
    [
        httpx.Response(200, json={"kind": "x", "pageInfo": {"totalResults": 0}}),
        httpx.Response(200, json={"items": []}),
        google_error(401, "youtubeSignupRequired"),
    ],
)
async def test_google_account_without_a_channel(provider: YouTubeProvider, response: httpx.Response) -> None:
    respx.get(f"{API}/channels").mock(return_value=response)
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_profile("tok", CHANNEL)
    assert caught.value.kind is ErrorKind.NO_ACCOUNT
    assert not caught.value.auth_error


@respx.mock
@pytest.mark.parametrize(
    ("status", "reason", "kind"),
    [
        (401, "authError", ErrorKind.AUTH),
        (403, "quotaExceeded", ErrorKind.QUOTA_EXHAUSTED),
        (403, "rateLimitExceeded", ErrorKind.RATE_LIMITED),
        (403, "accessNotConfigured", ErrorKind.MISCONFIGURED),
        (403, "insufficientPermissions", ErrorKind.REJECTED),
        (500, "backendError", ErrorKind.UNAVAILABLE),
    ],
)
async def test_api_errors(provider: YouTubeProvider, status: int, reason: str, kind: ErrorKind) -> None:
    respx.get(f"{API}/channels").mock(return_value=google_error(status, reason))
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_profile("tok", CHANNEL)
    assert (caught.value.kind, caught.value.reason) == (kind, reason)


# --- Content ----------------------------------------------------------------------------------------------------


@respx.mock
async def test_content_stats_match_the_expected_values(provider: YouTubeProvider) -> None:
    playlist = respx.get(f"{API}/playlistItems").respond(json=fixture("youtube/playlist_items"))
    videos = respx.get(f"{API}/videos").respond(json=fixture("youtube/videos"))
    stats = await provider.fetch_content_stats("tok", PROFILE)
    # The fixture also has a video under 3 days old, a live one and a private one: all left out.
    assert stats.summary.sample_size == 2
    assert stats.summary.avg_views == 20_000
    assert stats.summary.by_format["shorts"]["sample_size"] == 1
    assert stats.summary.by_format["shorts"]["er_by_views"] == pytest.approx(1000 / 30_000)
    assert stats.summary.er_by_followers == pytest.approx(750 / 84_500)
    assert playlist.calls.last.request.url.params["playlistId"] == "UUfakeChannel01"
    assert videos.calls.last.request.url.params["id"] == "vid-new,vid-short,vid-long,vid-live,vid-private"
    assert (playlist.call_count, videos.call_count) == (1, 1)  # quota: 1 unit each


@respx.mock
async def test_raw_holds_only_the_numbers_used(provider: YouTubeProvider) -> None:
    respx.get(f"{API}/playlistItems").respond(json=fixture("youtube/playlist_items"))
    respx.get(f"{API}/videos").respond(json=fixture("youtube/videos"))
    raw = (await provider.fetch_content_stats("tok", PROFILE)).raw
    assert raw["videos"][0] == {
        "id": "vid-short",
        "published_at": "2026-12-18T10:00:00+00:00",
        "duration_seconds": 45,
        "views": 30_000,
        "likes": 900,
        "comments": 100,
    }
    assert "Not stored" not in json.dumps(raw)


@respx.mock
async def test_only_the_latest_15_videos_count(provider: YouTubeProvider) -> None:
    template = fixture("youtube/videos")["items"][1]
    items = []
    for day in range(1, 19):  # 18 videos, oldest first, views = day of the month
        item = json.loads(json.dumps(template))
        item["id"] = f"v{day}"
        item["snippet"]["publishedAt"] = f"2026-12-{day:02d}T10:00:00Z"
        item["statistics"]["viewCount"] = str(day)
        items.append(item)
    respx.get(f"{API}/playlistItems").respond(json=fixture("youtube/playlist_items"))
    respx.get(f"{API}/videos").respond(json={"items": items})
    summary = (await provider.fetch_content_stats("tok", PROFILE)).summary
    assert summary.sample_size == 15
    assert summary.avg_views == pytest.approx(sum(range(4, 19)) / 15)


@respx.mock
@pytest.mark.parametrize(
    "response",
    [google_error(404, "playlistNotFound"), httpx.Response(200, json={"items": []}), httpx.Response(200, json={})],
)
async def test_channel_without_videos(provider: YouTubeProvider, response: httpx.Response) -> None:
    respx.get(f"{API}/playlistItems").mock(return_value=response)
    assert (await provider.fetch_content_stats("tok", PROFILE)).summary.sample_size == 0


@respx.mock
async def test_an_outage_fails_the_sync_instead_of_reporting_no_videos(provider: YouTubeProvider) -> None:
    respx.get(f"{API}/playlistItems").respond(json=fixture("youtube/playlist_items"))
    respx.get(f"{API}/videos").respond(503)
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_content_stats("tok", PROFILE)
    assert caught.value.transient


@respx.mock
async def test_broken_items_are_skipped(provider: YouTubeProvider) -> None:
    good = fixture("youtube/videos")["items"][1]
    broken = [None, "x", {}, {"id": "a", "snippet": {"publishedAt": "yesterday"}}, {"id": "b", "snippet": None}]
    respx.get(f"{API}/playlistItems").respond(json=fixture("youtube/playlist_items"))
    respx.get(f"{API}/videos").respond(json={"items": [*broken, good]})
    assert (await provider.fetch_content_stats("tok", PROFILE)).summary.sample_size == 1


# --- Demographics -----------------------------------------------------------------------------------------------


def reports(age_gender: httpx.Response, country: httpx.Response) -> respx.Route:
    def answer(request: httpx.Request) -> httpx.Response:
        return country if request.url.params["dimensions"] == "country" else age_gender

    return respx.get(REPORTS).mock(side_effect=answer)


@respx.mock
async def test_demographics(provider: YouTubeProvider) -> None:
    route = reports(
        httpx.Response(200, json=fixture("youtube/analytics_age_gender")),
        httpx.Response(200, json=fixture("youtube/analytics_country")),
    )
    sets = {item.dimension: item for item in await provider.fetch_demographics("tok", PROFILE)}
    assert {item.audience for item in sets.values()} == {"viewers"}
    pct = {name: {row["key"]: row["pct"] for row in item.data} for name, item in sets.items()}
    assert pct["age"] == {"18-24": 50.0, "25-34": 45.0, "65+": 5.0}  # Google says "age65-", Instagram "65+"
    assert pct["gender"] == {"female": 65.0, "male": 35.0}
    assert next(iter(pct["age_gender"])) == "25-34|female"
    assert pct["country"] == {"IN": 75.0, "US": 20.0, "GB": 5.0}
    params = route.calls[0].request.url.params
    assert (params["ids"], params["startDate"], params["endDate"]) == ("channel==MINE", "2026-09-22", "2026-12-20")


@respx.mock
async def test_small_channels_get_no_demographics(provider: YouTubeProvider) -> None:
    empty = {"kind": "youtubeAnalytics#resultTable", "columnHeaders": []}
    reports(httpx.Response(200, json=empty | {"rows": []}), httpx.Response(200, json=empty))
    assert await provider.fetch_demographics("tok", PROFILE) == []


@respx.mock
async def test_one_refused_report_does_not_lose_the_other(provider: YouTubeProvider) -> None:
    reports(google_error(403, "forbidden"), httpx.Response(200, json=fixture("youtube/analytics_country")))
    assert [item.dimension for item in await provider.fetch_demographics("tok", PROFILE)] == ["country"]


@respx.mock
async def test_demographics_stop_early_during_an_outage(provider: YouTubeProvider) -> None:
    route = reports(httpx.Response(503), httpx.Response(200, json=fixture("youtube/analytics_country")))
    assert await provider.fetch_demographics("tok", PROFILE) == []
    assert route.call_count == 3  # one report with its retries; the second isn't attempted


@respx.mock
async def test_expired_token_during_demographics_means_reconnect(provider: YouTubeProvider) -> None:
    reports(google_error(401, "authError"), google_error(401, "authError"))
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_demographics("tok", PROFILE)
    assert caught.value.auth_error


@respx.mock
async def test_an_analytics_outage_does_not_block_sign_in(provider: YouTubeProvider) -> None:
    route = reports(httpx.Response(503), httpx.Response(503))
    for _ in range(6):
        await provider.fetch_demographics("tok", PROFILE)
    assert route.call_count == 15  # five failing requests of three attempts each, then the analytics breaker is open
    respx.get(f"{API}/channels").respond(json=fixture("youtube/channels"))
    assert (await provider.fetch_profile("tok", CHANNEL)).followers == 84_500


# --- Found by the Gemini Helium review --------------------------------------------------------------------------


@respx.mock
async def test_used_up_data_quota_does_not_block_token_refresh(provider: YouTubeProvider) -> None:
    respx.get(f"{API}/channels").mock(return_value=google_error(403, "quotaExceeded"))
    for _ in range(6):
        with pytest.raises(ProviderError):
            await provider.fetch_profile("tok", CHANNEL)
    respx.post(TOKEN_URL).respond(json={"access_token": "new", "expires_in": 3599})
    assert (await provider.refresh(token_set())).access_token == "new"
    with pytest.raises(ProviderError) as caught:  # and that success must not reopen the exhausted data API
        await provider.fetch_profile("tok", CHANNEL)
    assert caught.value.reason == "circuit_open"


@respx.mock
@pytest.mark.parametrize(("part", "field"), [("status", "privacyStatus"), ("snippet", "liveBroadcastContent")])
async def test_a_video_that_may_be_private_or_live_is_left_out(
    provider: YouTubeProvider, part: str, field: str
) -> None:
    video = fixture("youtube/videos")["items"][1]
    del video[part][field]
    respx.get(f"{API}/playlistItems").respond(json=fixture("youtube/playlist_items"))
    respx.get(f"{API}/videos").respond(json={"items": [video]})
    assert (await provider.fetch_content_stats("tok", PROFILE)).summary.sample_size == 0


@respx.mock
@pytest.mark.parametrize("value", ["Infinity", "NaN", "true", "null"])
async def test_report_values_that_are_not_numbers_are_dropped(provider: YouTubeProvider, value: str) -> None:
    body = f'{{"rows": [["IN", {value}], ["US", 10]]}}'.encode()
    reports(httpx.Response(403), httpx.Response(200, content=body))
    data = (await provider.fetch_demographics("tok", PROFILE))[0].data
    assert data == [{"key": "US", "value": 10, "pct": 100.0}]


@respx.mock
async def test_an_absurd_token_lifetime_is_refused_not_a_crash(provider: YouTubeProvider) -> None:
    respx.post(TOKEN_URL).respond(json={"access_token": "a", "refresh_token": "r", "expires_in": 10**15})
    with pytest.raises(ProviderError) as caught:
        await provider.exchange_code("c")
    assert caught.value.kind is ErrorKind.BAD_RESPONSE


@respx.mock
async def test_no_scopes_granted_differs_from_not_told(provider: YouTubeProvider) -> None:
    respx.post(TOKEN_URL).respond(json={"access_token": "a", "refresh_token": "r", "expires_in": 9, "scope": ""})
    assert (await provider.refresh(token_set(scopes=("s",)))).scopes == ()


@respx.mock
@pytest.mark.parametrize("name", [None, "", " ", 5])
async def test_report_rows_without_a_name_are_dropped(provider: YouTubeProvider, name: object) -> None:
    reports(httpx.Response(403), httpx.Response(200, json={"rows": [[name, 50], ["US", 10]]}))
    data = (await provider.fetch_demographics("tok", PROFILE))[0].data
    assert data == [{"key": "US", "value": 10, "pct": 100.0}]


@respx.mock
async def test_list_accounts_brings_the_profile_so_sign_in_asks_once(provider: YouTubeProvider) -> None:
    route = respx.get(f"{API}/channels").respond(json=fixture("youtube/channels"))
    accounts = await provider.list_accounts("tok")
    assert route.call_count == 1
    profile = await provider.fetch_profile("tok", CHANNEL)
    assert accounts == [Account(CHANNEL, profile.username, profile)]


@respx.mock
async def test_another_channel_never_overwrites_this_one(provider: YouTubeProvider) -> None:
    respx.get(f"{API}/channels").respond(json=fixture("youtube/channels"))
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_profile("tok", "UCsomeoneElse")
    assert caught.value.auth_error


def test_a_token_without_an_expiry_is_refreshed(provider: YouTubeProvider) -> None:
    assert provider.needs_refresh(token_set(expires_at=None))


# --- Dashboard: posts, cities, views per month ---------------------------------------------------------------------


@respx.mock
async def test_posts_carry_what_the_dashboard_shows(provider: YouTubeProvider) -> None:
    videos = fixture("youtube/videos")
    videos["items"][1]["snippet"] |= {
        "title": "Desk setup",
        "thumbnails": {"medium": {"url": "https://i.ytimg.com/vi/a/mqdefault.jpg"}},
    }
    videos["items"][2]["snippet"]["thumbnails"] = {"medium": {"url": "https://evil.example/x.jpg"}}
    respx.get(f"{API}/playlistItems").respond(json=fixture("youtube/playlist_items"))
    respx.get(f"{API}/videos").respond(json=videos)
    short, long = (await provider.fetch_content_stats("tok", PROFILE)).posts  # not the new, live or private one
    assert (short.format, short.title, short.views) == ("shorts", "Desk setup", 30_000)
    assert short.url == "https://www.youtube.com/watch?v=vid-short"
    assert short.image_url == "https://i.ytimg.com/vi/a/mqdefault.jpg"
    assert (long.format, long.image_url) == ("long", None)


@respx.mock
async def test_lifetime_views(provider: YouTubeProvider) -> None:
    body = fixture("youtube/channels")
    body["items"][0]["statistics"]["viewCount"] = "123456789012"
    respx.get(f"{API}/channels").respond(json=body)
    assert (await provider.fetch_profile("tok", CHANNEL)).lifetime_views == 123_456_789_012


@respx.mock
async def test_city_shares_are_of_all_views_not_just_the_top_cities(provider: YouTubeProvider) -> None:
    answers = {
        "ageGroup,gender": [],
        "country": [["IN", 600], ["US", 270]] + [[f"X{n}", 1] for n in range(130)] + [["AE", -10]],
        "city": [["Mumbai", 100], ["Delhi", 50], ["/m/04vmp", 40]],
    }
    route = respx.get(REPORTS).mock(
        side_effect=lambda request: httpx.Response(200, json={"rows": answers[request.url.params["dimensions"]]})
    )
    *_, countries, cities = await provider.fetch_demographics("tok", PROFILE)
    assert len(countries.data) == 25
    assert (cities.audience, cities.dimension) == ("viewers", "city")
    assert [(row["key"], row["pct"]) for row in cities.data] == [("Mumbai", 10.0), ("Delhi", 5.0)]
    params = route.calls.last.request.url.params  # Google requires both of these for cities
    assert (params["sort"], params["maxResults"]) == ("-views", "25")


@respx.mock
async def test_no_city_shares_without_the_total(provider: YouTubeProvider) -> None:
    route = reports(httpx.Response(200, json={"rows": []}), httpx.Response(403))
    assert await provider.fetch_demographics("tok", PROFILE) == []
    assert route.call_count == 2  # cities weren't even asked for


@respx.mock
async def test_views_per_month(provider: YouTubeProvider) -> None:
    rows = [["2026-11", 5000], ["2026-12", 1200], ["soon", 1], ["2026-10", -4]]
    route = respx.get(REPORTS).respond(json={"rows": rows})
    months = await provider.fetch_monthly_views("tok", PROFILE)
    assert [(item.month.isoformat(), item.views) for item in months] == [("2026-11-01", 5000), ("2026-12-01", 1200)]
    params = route.calls.last.request.url.params
    assert (params["dimensions"], params["startDate"], params["endDate"]) == ("month", "2025-01-01", "2026-12-01")


@respx.mock
@pytest.mark.parametrize("answer", [httpx.Response(503), google_error(403, "forbidden"), httpx.Response(200, json={})])
async def test_missing_months_never_fail_a_sync(provider: YouTubeProvider, answer: httpx.Response) -> None:
    respx.get(REPORTS).mock(return_value=answer)
    assert await provider.fetch_monthly_views("tok", PROFILE) == []
