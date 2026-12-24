"""Instagram provider against fake Meta responses (spec section 10.1)."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Callable
from datetime import timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx

from app.core.circuit_breaker import CircuitBreakers
from app.modules.social.providers.base import ErrorKind, Profile, ProviderError, TokenSet
from app.modules.social.providers.http import ProviderHttp, create_http_client
from app.modules.social.providers.instagram import InstagramProvider
from tests.provider_support import NOW, fixture, no_sleep

CODE_URL = "https://api.instagram.com/oauth/access_token"
LONG_URL = "https://graph.instagram.com/access_token"
REFRESH_URL = "https://graph.instagram.com/refresh_access_token"
API = "https://graph.instagram.com/v25.0"
SCOPES = ("instagram_business_basic", "instagram_business_manage_insights")
USER = "17841400000000001"
PROFILE = Profile(USER, followers=10_000)
FULL = "views,reach,saved,shares,total_interactions"
FALLBACK = "reach,saved,total_interactions"
DAY = timedelta(days=1)

Answer = Callable[[str, str], httpx.Response]
"""(media id, metrics) -> response of the insights endpoint."""


@pytest.fixture
async def provider() -> AsyncIterator[InstagramProvider]:
    async with create_http_client() as client:
        yield InstagramProvider(
            ProviderHttp(client, CircuitBreakers(None), sleep=no_sleep),
            app_id="app-id",
            app_secret="app-secret",
            redirect_uri="https://api.example/callback",
            graph_version="v25.0",
            now=lambda: NOW,
        )


def meta_error(status: int, code: int, **extra: Any) -> httpx.Response:
    return httpx.Response(status, json={"error": {"message": "words", "type": "OAuthException", "code": code} | extra})


def ok(name: str) -> httpx.Response:
    return httpx.Response(200, json=fixture(f"instagram/{name}"))


UNSUPPORTED = meta_error(400, 100)


def mock_posts(answer: Answer, media: Any = None) -> respx.Route:
    respx.get(f"{API}/me/media").respond(json=media or fixture("instagram/media"))

    async def insights(request: httpx.Request, media_id: str) -> httpx.Response:
        await asyncio.sleep(0.002)  # like a real network: other calls get their turn meanwhile
        return answer(media_id, request.url.params["metric"])

    return respx.get(url__regex=rf"^{API}/(?P<media_id>\d+)/insights").mock(side_effect=insights)


def spec_example(media_id: str, metric: str) -> httpx.Response:
    if media_id == "101":
        return ok("insights_reel")
    return UNSUPPORTED if metric == FULL else ok("insights_feed")


def many_posts(count: int) -> dict[str, Any]:
    template = fixture("instagram/media")["data"][0]
    return {"data": [template | {"id": str(200 + n)} for n in range(count)]}


# --- Sign-in ----------------------------------------------------------------------------------------------------


def test_authorize_url(provider: InstagramProvider) -> None:
    url = urlsplit(provider.authorize_url("s&t"))
    assert f"{url.scheme}://{url.netloc}{url.path}" == "https://www.instagram.com/oauth/authorize"
    assert {key: values[0] for key, values in parse_qs(url.query).items()} == {
        "client_id": "app-id",
        "redirect_uri": "https://api.example/callback",
        "response_type": "code",
        "scope": ",".join(SCOPES),
        "state": "s&t",
    }


@respx.mock
@pytest.mark.parametrize("wrapped", [True, False])
@pytest.mark.parametrize("permissions", [",".join(SCOPES), list(SCOPES)])
async def test_exchange_code_returns_the_long_lived_token(
    provider: InstagramProvider, wrapped: bool, permissions: object
) -> None:
    short = {"access_token": "short", "user_id": 17841400000000001, "permissions": permissions}
    first = respx.post(CODE_URL).respond(json={"data": [short]} if wrapped else short)
    second = respx.get(LONG_URL).respond(json={"access_token": "long", "token_type": "bearer", "expires_in": 5183944})
    tokens = await provider.exchange_code("AQB-code#_")
    assert tokens == TokenSet(
        access_token="long", expires_at=NOW + timedelta(seconds=5183944), refreshed_at=NOW, scopes=SCOPES
    )
    form = parse_qs(first.calls.last.request.content.decode())
    assert form["code"] == ["AQB-code"]
    assert dict(second.calls.last.request.url.params) == {
        "grant_type": "ig_exchange_token",
        "client_secret": "app-secret",
        "access_token": "short",
    }


@respx.mock
async def test_scopes_are_unknown_when_instagram_does_not_list_them(provider: InstagramProvider) -> None:
    respx.post(CODE_URL).respond(json={"access_token": "short", "user_id": "1"})
    respx.get(LONG_URL).respond(json={"access_token": "long", "expires_in": 5183944})
    assert (await provider.exchange_code("c")).scopes is None


@respx.mock
@pytest.mark.parametrize(
    ("message", "kind"),
    [
        ("Matching code was not found or was already used", ErrorKind.REJECTED),
        ("Invalid platform app", ErrorKind.MISCONFIGURED),  # what Meta really answers for a wrong app id
    ],
)
async def test_refused_code(provider: InstagramProvider, message: str, kind: ErrorKind) -> None:
    respx.post(CODE_URL).respond(400, json={"error_type": "OAuthException", "code": 400, "error_message": message})
    with pytest.raises(ProviderError) as caught:
        await provider.exchange_code("c")
    assert caught.value.kind is kind


@respx.mock
async def test_the_code_is_sent_once_even_if_instagram_fails(provider: InstagramProvider) -> None:
    route = respx.post(CODE_URL).respond(500)
    with pytest.raises(ProviderError) as caught:
        await provider.exchange_code("c")
    assert caught.value.kind is ErrorKind.UNAVAILABLE
    assert route.call_count == 1


@respx.mock
async def test_refresh(provider: InstagramProvider) -> None:
    route = respx.get(REFRESH_URL).respond(json={"access_token": "new", "token_type": "bearer", "expires_in": 5183944})
    old = TokenSet("old", expires_at=NOW + 5 * DAY, scopes=SCOPES)
    new = await provider.refresh(old)
    assert (new.access_token, new.refreshed_at, new.scopes) == ("new", NOW, SCOPES)
    assert new.expires_at == NOW + timedelta(seconds=5183944)
    assert dict(route.calls.last.request.url.params) == {"grant_type": "ig_refresh_token", "access_token": "old"}


async def test_an_expired_token_cannot_be_refreshed(provider: InstagramProvider) -> None:
    with pytest.raises(ProviderError) as caught:  # no mock: it must not even try
        await provider.refresh(TokenSet("old", expires_at=NOW - DAY))
    assert caught.value.auth_error


@pytest.mark.parametrize(
    ("days_left", "days_old", "due"),
    [(11, 49, False), (9, 51, True), (9, 0.5, False), (9, None, True), (-1, 61, True)],
)
def test_needs_refresh(provider: InstagramProvider, days_left: float, days_old: float | None, due: bool) -> None:
    refreshed_at = None if days_old is None else NOW - days_old * DAY
    assert provider.needs_refresh(TokenSet("t", NOW + days_left * DAY, refreshed_at=refreshed_at)) is due


# --- Profile and errors -----------------------------------------------------------------------------------------


@respx.mock
@pytest.mark.parametrize("wrapped", [True, False])
async def test_profile(provider: InstagramProvider, wrapped: bool) -> None:
    me = fixture("instagram/me")
    route = respx.get(f"{API}/me").respond(json={"data": [me]} if wrapped else me)
    assert await provider.fetch_profile("tok") == Profile(
        platform_user_id=USER,  # not "id", which differs per app
        username="fake.creator",
        display_name="Fake Creator",
        avatar_url="https://scontent.cdninstagram.com/fake.jpg?sig=1",
        followers=10_000,
        content_count=321,
        account_type="MEDIA_CREATOR",
    )
    request = route.calls.last.request
    assert request.headers["authorization"] == "Bearer tok"
    assert "tok" not in str(request.url)


@respx.mock
async def test_profile_without_a_user_id_is_refused(provider: InstagramProvider) -> None:
    respx.get(f"{API}/me").respond(json={"id": "9", "username": "x"})
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_profile("tok")
    assert caught.value.kind is ErrorKind.BAD_RESPONSE


@respx.mock
@pytest.mark.parametrize(
    ("response", "kind"),
    [
        (meta_error(400, 190), ErrorKind.AUTH),  # Meta uses 400, not 401, for a bad token
        (meta_error(401, 190), ErrorKind.AUTH),
        (httpx.Response(401), ErrorKind.AUTH),
        (meta_error(400, 4), ErrorKind.QUOTA_EXHAUSTED),
        (meta_error(400, 17), ErrorKind.RATE_LIMITED),
        (meta_error(400, 80002), ErrorKind.RATE_LIMITED),
        (meta_error(400, 2), ErrorKind.UNAVAILABLE),
        (meta_error(400, 1, is_transient=True), ErrorKind.UNAVAILABLE),
        (meta_error(400, 10), ErrorKind.REJECTED),
        (httpx.Response(400, json={"error": "text"}), ErrorKind.REJECTED),
        (httpx.Response(500, text="<html>"), ErrorKind.UNAVAILABLE),
    ],
)
async def test_errors(provider: InstagramProvider, response: httpx.Response, kind: ErrorKind) -> None:
    respx.get(f"{API}/me").mock(return_value=response)
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_profile("tok")
    assert caught.value.kind is kind


# --- Content ----------------------------------------------------------------------------------------------------


@respx.mock
async def test_content_stats_match_the_expected_values(provider: InstagramProvider) -> None:
    route = mock_posts(spec_example)
    stats = await provider.fetch_content_stats("tok", PROFILE)
    assert stats.summary.avg_views == 20_000
    assert stats.summary.sample_size == 2
    assert stats.summary.er_by_followers == pytest.approx(0.05)
    assert stats.summary.er_by_reach == pytest.approx(0.05)
    assert stats.summary.median_views == 20_000
    assert stats.summary.by_format["REELS"]["avg_views"] == 20_000
    assert stats.summary.by_format["REELS"]["er_by_reach"] == pytest.approx(700 / 15_000)
    assert stats.summary.by_format["FEED"]["avg_views"] is None
    assert stats.summary.by_format["FEED"]["er_by_reach"] == pytest.approx(300 / 5_000)
    asked = {(call.request.url.path.split("/")[2], call.request.url.params["metric"]) for call in route.calls}
    assert asked == {("101", FULL), ("102", FULL), ("102", FALLBACK)}  # 103 is under 24 hours old


@respx.mock
async def test_raw_holds_only_the_numbers_used(provider: InstagramProvider) -> None:
    mock_posts(spec_example)
    raw = (await provider.fetch_content_stats("tok", PROFILE)).raw
    assert raw["posts"][0] == {
        "id": "101",
        "published_at": "2026-12-20T10:00:00+00:00",
        "format": "REELS",
        "views": 20_000,
        "reach": 15_000,
        "interactions": 700,
    }
    assert "permalink" not in json.dumps(raw)


def insights(**values: int) -> httpx.Response:
    return httpx.Response(200, json={"data": [{"name": k, "values": [{"value": v}]} for k, v in values.items()]})


@respx.mock
async def test_interactions_are_added_up_when_instagram_gives_no_total(provider: InstagramProvider) -> None:
    mock_posts(lambda *_: insights(reach=1000, saved=30, shares=20))
    raw = (await provider.fetch_content_stats("tok", PROFILE)).raw
    assert raw["posts"][0]["interactions"] == 500 + 50 + 30 + 20


@respx.mock
async def test_hidden_likes_make_the_total_unknown_rather_than_too_low(provider: InstagramProvider) -> None:
    media = fixture("instagram/media")
    del media["data"][0]["like_count"]
    mock_posts(lambda *_: insights(reach=1000, saved=30), media)
    raw = (await provider.fetch_content_stats("tok", PROFILE)).raw
    assert raw["posts"][0]["interactions"] is None


@respx.mock
async def test_posts_without_insights_are_skipped(provider: InstagramProvider) -> None:
    # E.g. published before the account became Professional.
    mock_posts(lambda media_id, metric: UNSUPPORTED if media_id == "102" else spec_example(media_id, metric))
    assert (await provider.fetch_content_stats("tok", PROFILE)).summary.sample_size == 1


@respx.mock
async def test_only_the_latest_12_posts_are_asked_about(provider: InstagramProvider) -> None:
    route = mock_posts(lambda *_: ok("insights_reel"), many_posts(30))
    assert (await provider.fetch_content_stats("tok", PROFILE)).summary.sample_size == 12
    assert route.call_count == 12


@respx.mock
async def test_one_permanently_broken_post_does_not_block_the_account(provider: InstagramProvider) -> None:
    mock_posts(lambda media_id, _: httpx.Response(500) if media_id == "205" else ok("insights_reel"), many_posts(12))
    assert (await provider.fetch_content_stats("tok", PROFILE)).summary.sample_size == 11


@respx.mock
async def test_an_outage_fails_the_sync_instead_of_averaging_what_is_left(provider: InstagramProvider) -> None:
    mock_posts(lambda media_id, _: httpx.Response(500) if int(media_id) >= 204 else ok("insights_reel"), many_posts(12))
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_content_stats("tok", PROFILE)
    assert caught.value.transient


@respx.mock
async def test_three_failing_posts_are_too_many_to_ignore(provider: InstagramProvider) -> None:
    # Spread out, so the circuit breaker stays closed and only the limit on broken posts can stop this.
    broken = {"200", "204", "208"}
    mock_posts(lambda media_id, _: httpx.Response(500) if media_id in broken else ok("insights_reel"), many_posts(12))
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_content_stats("tok", PROFILE)
    assert (caught.value.kind, caught.value.status_code) == (ErrorKind.UNAVAILABLE, 500)


@respx.mock
@pytest.mark.parametrize("code", [190, 4, 17])
async def test_expired_tokens_and_rate_limits_stop_at_once(provider: InstagramProvider, code: int) -> None:
    route = mock_posts(lambda *_: meta_error(400, code), many_posts(12))
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_content_stats("tok", PROFILE)
    assert caught.value.auth_error is (code == 190)
    assert route.call_count <= 8  # the 4 running, and at most 4 that had just started


@respx.mock
async def test_strange_media_entries_are_ignored(provider: InstagramProvider) -> None:
    media = fixture("instagram/media")
    good = media["data"][0]
    media["data"] = [
        None,
        {},
        good | {"id": "../me"},
        good | {"timestamp": "never"},
        good | {"media_product_type": "AD"},
        good | {"media_product_type": "STORY"},
        good,
    ]
    route = mock_posts(lambda *_: ok("insights_reel"), media)
    assert (await provider.fetch_content_stats("tok", PROFILE)).summary.sample_size == 1
    assert route.call_count == 1


@respx.mock
async def test_account_without_posts(provider: InstagramProvider) -> None:
    mock_posts(spec_example, {"data": []})
    assert (await provider.fetch_content_stats("tok", PROFILE)).summary.sample_size == 0


# --- Demographics -----------------------------------------------------------------------------------------------


def breakdown(keys: list[str], rows: list[tuple[list[str], int]]) -> httpx.Response:
    results = [{"dimension_values": values, "value": value} for values, value in rows]
    total = {"breakdowns": [{"dimension_keys": keys, "results": results}]}
    return httpx.Response(200, json={"data": [{"name": "x", "total_value": total}]})


def mock_demographics(answer: Callable[[str, str], httpx.Response]) -> respx.Route:
    return respx.get(f"{API}/{USER}/insights").mock(
        side_effect=lambda request: answer(request.url.params["metric"], request.url.params["breakdown"])
    )


@respx.mock
async def test_demographics_ask_for_every_audience_and_breakdown(provider: InstagramProvider) -> None:
    route = mock_demographics(lambda _, name: breakdown([name], [(["a"], 1), (["b"], 3)]))
    sets = await provider.fetch_demographics("tok", PROFILE)
    assert {(item.audience, item.dimension) for item in sets} == {
        (audience, dimension)
        for audience in ("followers", "engaged")
        for dimension in ("age", "gender", "country", "city")
    }
    assert [row["key"] for row in sets[0].data] == ["b", "a"]
    params = dict(route.calls[0].request.url.params)
    assert params == {
        "metric": "follower_demographics",
        "period": "lifetime",
        "timeframe": "this_month",
        "breakdown": params["breakdown"],
        "metric_type": "total_value",
    }


@respx.mock
async def test_the_timeframe_meta_adds_is_not_part_of_the_key(provider: InstagramProvider) -> None:
    # As in Meta's own sample response: dimension_keys ["timeframe", "country"].
    mock_demographics(lambda _, name: ok("demographics") if name == "country" else UNSUPPORTED)
    data = (await provider.fetch_demographics("tok", PROFILE))[0].data
    assert data == [{"key": "IN", "value": 800, "pct": 80.0}, {"key": "US", "value": 200, "pct": 20.0}]


@respx.mock
async def test_combined_dimensions_are_joined(provider: InstagramProvider) -> None:
    mock_demographics(lambda *_: breakdown(["age", "gender"], [(["18-24", "F"], 5)]))
    assert (await provider.fetch_demographics("tok", PROFILE))[0].data[0]["key"] == "18-24|F"


@respx.mock
async def test_city_shares_are_of_all_followers_not_just_the_top_45(provider: InstagramProvider) -> None:
    def answer(_: str, name: str) -> httpx.Response:
        if name == "country":
            return breakdown(["country"], [(["IN"], 900), (["US"], 100)])
        return breakdown(["city"], [(["Delhi"], 200)]) if name == "city" else UNSUPPORTED

    mock_demographics(answer)
    cities = [item for item in await provider.fetch_demographics("tok", PROFILE) if item.dimension == "city"]
    assert cities[0].data == [{"key": "Delhi", "value": 200, "pct": 20.0}]


@respx.mock
@pytest.mark.parametrize("response", [UNSUPPORTED, httpx.Response(200, json={"data": []}), meta_error(400, 10)])
async def test_small_accounts_get_no_demographics(provider: InstagramProvider, response: httpx.Response) -> None:
    route = mock_demographics(lambda *_: response)
    assert await provider.fetch_demographics("tok", PROFILE) == []
    assert route.call_count == 6  # cities aren't requested without a country total to measure them against


@respx.mock
async def test_demographics_keep_what_was_read_before_an_outage(provider: InstagramProvider) -> None:
    calls = iter([breakdown(["x"], [(["a"], 1)]), *[httpx.Response(503)] * 20])
    route = mock_demographics(lambda *_: next(calls))
    assert len(await provider.fetch_demographics("tok", PROFILE)) == 1
    assert route.call_count == 4  # one success, then one call with its two retries


@respx.mock
async def test_expired_token_during_demographics_means_reconnect(provider: InstagramProvider) -> None:
    mock_demographics(lambda *_: meta_error(400, 190))
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_demographics("tok", PROFILE)
    assert caught.value.auth_error


# --- Found by the Gemini Helium review --------------------------------------------------------------------------


@respx.mock
async def test_cities_without_a_country_total_are_left_out(provider: InstagramProvider) -> None:
    # Delhi would otherwise read "100%" because it is the only city listed.
    mock_demographics(lambda _, name: breakdown(["city"], [(["Delhi"], 20)]) if name == "city" else UNSUPPORTED)
    assert await provider.fetch_demographics("tok", PROFILE) == []


@respx.mock
async def test_a_server_error_never_costs_a_reel_its_views(provider: InstagramProvider) -> None:
    # Asking again without "views" would succeed here, and save a popular Reel as having unknown views.
    route = mock_posts(
        lambda media_id, metric: httpx.Response(500) if (media_id, metric) == ("205", FULL) else ok("insights_reel"),
        many_posts(12),
    )
    raw = (await provider.fetch_content_stats("tok", PROFILE)).raw
    assert "205" not in {post["id"] for post in raw["posts"]}
    asked = [call.request.url.params["metric"] for call in route.calls if "/205/" in call.request.url.path]
    assert asked == [FULL] * 3


@respx.mock
@pytest.mark.parametrize(("posts", "failing", "accepted"), [(1, 1, 0), (2, 2, 0), (3, 1, 0), (4, 1, 3), (8, 2, 6)])
async def test_only_a_small_share_of_posts_may_be_broken(
    provider: InstagramProvider, posts: int, failing: int, accepted: int
) -> None:
    broken = {"200", "204"} if failing == 2 and posts > 2 else {str(200 + n) for n in range(failing)}
    mock_posts(
        lambda media_id, _: httpx.Response(500) if media_id in broken else ok("insights_reel"), many_posts(posts)
    )
    if accepted:
        assert (await provider.fetch_content_stats("tok", PROFILE)).summary.sample_size == accepted
    else:  # the last good snapshot stays, instead of being replaced by an empty or skewed one
        with pytest.raises(ProviderError) as caught:
            await provider.fetch_content_stats("tok", PROFILE)
        assert caught.value.transient


@respx.mock
async def test_a_sum_with_a_missing_part_is_unknown(provider: InstagramProvider) -> None:
    # The reduced metrics don't include shares, so likes + comments + saves alone would be too low.
    mock_posts(lambda _, metric: UNSUPPORTED if metric == FULL else insights(reach=1000, saved=30))
    raw = (await provider.fetch_content_stats("tok", PROFILE)).raw
    assert raw["posts"][0]["interactions"] is None


@respx.mock
@pytest.mark.parametrize("permissions", ["", []])
async def test_no_permissions_granted_differs_from_not_told(provider: InstagramProvider, permissions: object) -> None:
    respx.post(CODE_URL).respond(json={"access_token": "short", "permissions": permissions})
    respx.get(LONG_URL).respond(json={"access_token": "long", "expires_in": 5183944})
    assert (await provider.exchange_code("c")).scopes == ()


@respx.mock
async def test_a_graph_api_outage_does_not_block_sign_in(provider: InstagramProvider) -> None:
    respx.get(f"{API}/me").respond(503)
    for _ in range(6):
        with pytest.raises(ProviderError):
            await provider.fetch_profile("tok")
    respx.get(REFRESH_URL).respond(json={"access_token": "new", "expires_in": 5183944})
    assert (await provider.refresh(TokenSet("old", expires_at=NOW + DAY))).access_token == "new"


@respx.mock
@pytest.mark.parametrize("readable", [0, 1])
async def test_refused_posts_do_not_make_room_for_broken_ones(provider: InstagramProvider, readable: int) -> None:
    # 12 posts, but Meta refuses most: two server errors are then most of what could be read.
    def answer(media_id: str, _: str) -> httpx.Response:
        if media_id in {"200", "201"}:
            return httpx.Response(500)
        return ok("insights_reel") if int(media_id) < 202 + readable else UNSUPPORTED

    mock_posts(answer, many_posts(12))
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_content_stats("tok", PROFILE)
    assert caught.value.transient


@respx.mock
async def test_a_maintenance_page_is_an_outage_not_one_broken_post(provider: InstagramProvider) -> None:
    page = httpx.Response(200, text="<html>Maintenance</html>")
    mock_posts(lambda media_id, _: page if media_id == "205" else ok("insights_reel"), many_posts(12))
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_content_stats("tok", PROFILE)
    assert caught.value.reason == "not_json"


@respx.mock
async def test_stops_asking_once_too_many_posts_are_broken(provider: InstagramProvider) -> None:
    def answer(media_id: str, _: str) -> httpx.Response:
        return httpx.Response(500) if int(media_id) < 203 else ok("insights_reel")

    route = mock_posts(answer, many_posts(12))
    with pytest.raises(ProviderError):
        await provider.fetch_content_stats("tok", PROFILE)
    assert route.call_count < 3 * 3 + 9  # three attempts for each broken post, and not all of the other nine
