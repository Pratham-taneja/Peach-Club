"""Instagram provider (Unified login) against fake Meta responses (spec section 10.1)."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
from collections.abc import AsyncIterator, Callable
from datetime import datetime, timedelta
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
import respx

from app.core.circuit_breaker import CircuitBreakers
from app.modules.social.providers.base import Account, ErrorKind, Profile, ProviderError, TokenSet
from app.modules.social.providers.http import ProviderHttp, create_http_client
from app.modules.social.providers.instagram import InstagramProvider
from tests.provider_support import NOW, fixture, no_sleep

API = "https://graph.facebook.com/v27.0"
CODE_URL = f"{API}/oauth/access_token"
ACCOUNTS_URL = f"{API}/me/assigned_instagram_accounts"
PROOF = hmac.new(b"app-secret", b"tok", hashlib.sha256).hexdigest()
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
            config_id="config-id",
            redirect_uri="https://api.example/callback",
            graph_version="v27.0",
            now=lambda: NOW,
        )


def meta_error(status: int, code: int, **extra: Any) -> httpx.Response:
    return httpx.Response(status, json={"error": {"message": "words", "type": "OAuthException", "code": code} | extra})


def ok(name: str) -> httpx.Response:
    return httpx.Response(200, json=fixture(f"instagram/{name}"))


UNSUPPORTED = meta_error(400, 100)


def mock_posts(answer: Answer, media: Any = None) -> respx.Route:
    respx.get(f"{API}/{USER}/media").respond(json=media or fixture("instagram/media"))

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
    assert f"{url.scheme}://{url.netloc}{url.path}" == "https://www.facebook.com/v27.0/dialog/oauth"
    assert {key: values[0] for key, values in parse_qs(url.query).items()} == {
        "client_id": "app-id",
        "config_id": "config-id",  # holds the permissions, so no "scope"
        "redirect_uri": "https://api.example/callback",
        "response_type": "code",
        "prompt": "login",
        "override_default_response_type": "true",
        "state": "s&t",
    }


def test_only_reads_profile_and_insights(provider: InstagramProvider) -> None:
    # The privacy policy promises no messages, no posting and no ads. The configuration in Meta must match this.
    assert provider.required_scopes == ("instagram_basic", "instagram_manage_insights")


@respx.mock
@pytest.mark.parametrize("extra", [{}, {"expires_in": 0}])
async def test_exchange_code_returns_a_token_that_never_expires(
    provider: InstagramProvider, extra: dict[str, int]
) -> None:
    route = respx.post(CODE_URL).respond(json={"access_token": "tok", "token_type": "bearer"} | extra)
    assert await provider.exchange_code("the-code") == TokenSet("tok", expires_at=None, refreshed_at=NOW)
    request = route.calls.last.request
    assert request.url.query == b""  # the app secret and the code travel in the body, not in the address
    assert parse_qs(request.content.decode()) == {
        "client_id": ["app-id"],
        "client_secret": ["app-secret"],
        "redirect_uri": ["https://api.example/callback"],
        "code": ["the-code"],
    }


@respx.mock
async def test_a_configuration_with_60_day_tokens_works_too(provider: InstagramProvider) -> None:
    respx.post(CODE_URL).respond(json={"access_token": "tok", "expires_in": 5183944})
    assert (await provider.exchange_code("c")).expires_at == NOW + timedelta(seconds=5183944)


@respx.mock
@pytest.mark.parametrize("body", [{}, {"access_token": ""}, {"access_token": "tok", "expires_in": "soon"}])
async def test_an_unusable_token_answer_is_refused(provider: InstagramProvider, body: dict[str, str]) -> None:
    respx.post(CODE_URL).respond(json=body)
    with pytest.raises(ProviderError) as caught:
        await provider.exchange_code("c")
    assert caught.value.kind is ErrorKind.BAD_RESPONSE


def refused(code: int, message: str, **extra: Any) -> httpx.Response:
    return httpx.Response(400, json={"error": {"message": message, "type": "OAuthException", "code": code} | extra})


@respx.mock
@pytest.mark.parametrize(
    ("response", "kind"),
    [
        (refused(100, "This authorization code has been used."), ErrorKind.REJECTED),
        (refused(100, "This authorization code has expired."), ErrorKind.REJECTED),
        (refused(101, "Invalid Client ID"), ErrorKind.MISCONFIGURED),  # what Meta really answers for a wrong app id
        (refused(101, "Error validating application", error_subcode=5), ErrorKind.MISCONFIGURED),
        (httpx.Response(500, json={"error": {"code": 101}}), ErrorKind.UNAVAILABLE),  # Meta's trouble, not ours
        (refused(1, "Error validating client secret."), ErrorKind.MISCONFIGURED),
        (refused(191, "Can't load URL"), ErrorKind.MISCONFIGURED),  # a return address not registered with Meta
        (
            refused(100, "... your redirect_uri is identical to the one ...", error_subcode=36008),
            ErrorKind.MISCONFIGURED,
        ),
        (refused(1, "An unknown error occurred"), ErrorKind.UNAVAILABLE),
        (refused(1, "An unknown error occurred", is_transient=True), ErrorKind.UNAVAILABLE),
    ],
)
async def test_refused_code(provider: InstagramProvider, response: httpx.Response, kind: ErrorKind) -> None:
    respx.post(CODE_URL).mock(return_value=response)
    with pytest.raises(ProviderError) as caught:
        await provider.exchange_code("c")
    assert caught.value.kind is kind


@respx.mock
async def test_the_code_is_sent_once_even_if_meta_fails(provider: InstagramProvider) -> None:
    route = respx.post(CODE_URL).respond(500)
    with pytest.raises(ProviderError) as caught:
        await provider.exchange_code("c")
    assert caught.value.kind is ErrorKind.UNAVAILABLE
    assert route.call_count == 1


@pytest.mark.parametrize(("expires_at", "due"), [(None, False), (NOW + DAY, False), (NOW, True), (NOW - DAY, True)])
def test_only_an_expired_token_needs_attention(
    provider: InstagramProvider, expires_at: datetime | None, due: bool
) -> None:
    assert provider.needs_refresh(TokenSet("t", expires_at=expires_at)) is due


async def test_tokens_cannot_be_refreshed_so_the_creator_reconnects(provider: InstagramProvider) -> None:
    with pytest.raises(ProviderError) as caught:  # no mock: it must not call Meta
        await provider.refresh(TokenSet("old", expires_at=NOW - DAY))
    assert caught.value.auth_error


# --- Accounts ---------------------------------------------------------------------------------------------------


def shared(*accounts: tuple[str, str], after: str | None = None) -> httpx.Response:
    paging = {"cursors": {"after": after}, "next": "https://graph.facebook.com/next"} if after else {}
    return httpx.Response(200, json={"data": [{"id": i, "username": name} for i, name in accounts], "paging": paging})


@respx.mock
async def test_list_accounts(provider: InstagramProvider) -> None:
    route = respx.get(ACCOUNTS_URL).mock(return_value=shared((USER, "one"), ("17841400000000002", "two")))
    assert await provider.list_accounts("tok") == [Account(USER, "one"), Account("17841400000000002", "two")]
    request = route.calls.last.request
    assert request.headers["authorization"] == "Bearer tok"
    assert dict(request.url.params) == {"fields": "id,username", "limit": "100", "appsecret_proof": PROOF}


@respx.mock
async def test_list_accounts_reads_every_page_without_following_links(provider: InstagramProvider) -> None:
    pages = iter([shared(("1", "a"), after="CURSOR"), shared(("2", "b"))])
    route = respx.get(ACCOUNTS_URL).mock(side_effect=lambda _: next(pages))
    assert [account.id for account in await provider.list_accounts("tok")] == ["1", "2"]
    assert route.call_count == 2
    assert route.calls.last.request.url.params["after"] == "CURSOR"


@respx.mock
async def test_list_accounts_stops_if_the_pages_never_end(provider: InstagramProvider) -> None:
    route = respx.get(ACCOUNTS_URL).mock(return_value=shared(("1", "a"), after="SAME"))
    assert await provider.list_accounts("tok") == [Account("1", "a")]
    assert route.call_count <= 10


@respx.mock
@pytest.mark.parametrize("body", [{"data": []}, {}, {"data": [None, {}, {"id": "../me"}, {"username": "x"}]}])
async def test_sharing_no_usable_account_is_its_own_error(provider: InstagramProvider, body: dict[str, Any]) -> None:
    # E.g. the creator's account is a personal one, or belongs to another business portfolio.
    respx.get(ACCOUNTS_URL).respond(json=body)
    with pytest.raises(ProviderError) as caught:
        await provider.list_accounts("tok")
    assert caught.value.kind is ErrorKind.NO_ACCOUNT


# --- Profile and errors -----------------------------------------------------------------------------------------


@respx.mock
async def test_profile(provider: InstagramProvider) -> None:
    route = respx.get(f"{API}/{USER}").respond(json=fixture("instagram/profile"))
    assert await provider.fetch_profile("tok", USER) == Profile(
        platform_user_id=USER,
        username="fake.creator",
        display_name="Fake Creator",
        avatar_url="https://scontent.cdninstagram.com/fake.jpg?sig=1",
        followers=10_000,
        content_count=321,
    )
    request = route.calls.last.request
    assert request.headers["authorization"] == "Bearer tok"
    assert dict(request.url.params) == {
        "fields": "id,username,name,profile_picture_url,followers_count,media_count",
        "appsecret_proof": PROOF,  # a stolen token is useless without our app secret
    }
    assert "tok" not in str(request.url)


@respx.mock
async def test_an_empty_profile_is_refused(provider: InstagramProvider) -> None:
    respx.get(f"{API}/{USER}").respond(json={})
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_profile("tok", USER)
    assert caught.value.kind is ErrorKind.BAD_RESPONSE


@respx.mock
@pytest.mark.parametrize(
    ("response", "kind"),
    [
        (meta_error(400, 190), ErrorKind.AUTH),  # Meta uses 400, not 401, for a bad token
        (meta_error(401, 190), ErrorKind.AUTH),
        (meta_error(400, 102), ErrorKind.AUTH),  # "API Session": also a token that ended
        (meta_error(400, 102, error_subcode=463), ErrorKind.AUTH),
        (httpx.Response(401), ErrorKind.AUTH),
        (meta_error(400, 100, error_subcode=33), ErrorKind.AUTH),  # the account isn't shared with us any more
        (meta_error(400, 100), ErrorKind.REJECTED),
        (refused(100, "Invalid appsecret_proof provided in the API argument"), ErrorKind.MISCONFIGURED),
        (meta_error(400, 4), ErrorKind.QUOTA_EXHAUSTED),
        (meta_error(400, 17), ErrorKind.RATE_LIMITED),
        (meta_error(400, 80002), ErrorKind.RATE_LIMITED),
        (meta_error(400, 2), ErrorKind.UNAVAILABLE),
        (meta_error(400, 1), ErrorKind.UNAVAILABLE),  # "API Unknown: possibly a temporary issue"
        (meta_error(400, 1, is_transient=True), ErrorKind.UNAVAILABLE),
        (meta_error(400, 10), ErrorKind.REJECTED),
        (httpx.Response(400, json={"error": "text"}), ErrorKind.REJECTED),
        (httpx.Response(400, json={"error": {"code": 100, "message": 5}}), ErrorKind.REJECTED),
        (httpx.Response(500, text="<html>"), ErrorKind.UNAVAILABLE),
    ],
)
async def test_errors(provider: InstagramProvider, response: httpx.Response, kind: ErrorKind) -> None:
    respx.get(f"{API}/{USER}").mock(return_value=response)
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_profile("tok", USER)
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
async def test_a_deleted_post_does_not_disconnect_the_account(provider: InstagramProvider) -> None:
    gone = meta_error(400, 100, error_subcode=33)
    mock_posts(lambda media_id, metric: gone if media_id == "102" else spec_example(media_id, metric))
    assert (await provider.fetch_content_stats("tok", PROFILE)).summary.sample_size == 1


@respx.mock
async def test_every_data_call_is_signed_with_the_app_secret(provider: InstagramProvider) -> None:
    mock_demographics(lambda _, name: breakdown([name], [(["a"], 1)]))  # first: the posts' pattern matches it too
    mock_posts(spec_example)
    await provider.fetch_content_stats("tok", PROFILE)
    await provider.fetch_demographics("tok", PROFILE)
    assert respx.calls.call_count > 10
    assert {call.request.url.params.get("appsecret_proof") for call in respx.calls} == {PROOF}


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
@pytest.mark.parametrize("answer", [meta_error(400, 2), meta_error(400, 1), meta_error(400, 100, is_transient=True)])
async def test_a_temporary_error_sent_as_a_400_costs_one_post_too(
    provider: InstagramProvider, answer: httpx.Response
) -> None:
    mock_posts(lambda media_id, _: answer if media_id == "205" else ok("insights_reel"), many_posts(12))
    assert (await provider.fetch_content_stats("tok", PROFILE)).summary.sample_size == 11


@respx.mock
async def test_a_timeout_on_one_post_still_fails_the_sync(provider: InstagramProvider) -> None:
    def answer(media_id: str, _: str) -> httpx.Response:
        if media_id == "205":
            raise httpx.ReadTimeout("slow")
        return ok("insights_reel")

    mock_posts(answer, many_posts(12))
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_content_stats("tok", PROFILE)
    assert caught.value.reason == "timeout"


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
        "appsecret_proof": PROOF,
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
async def test_a_data_outage_does_not_block_the_code_exchange(provider: InstagramProvider) -> None:
    # A code works once and expires, so it is worth exchanging even while data calls are paused.
    respx.get(f"{API}/{USER}").respond(503)
    for _ in range(6):
        with pytest.raises(ProviderError):
            await provider.fetch_profile("tok", USER)
    respx.post(CODE_URL).respond(json={"access_token": "new"})
    assert (await provider.exchange_code("c")).access_token == "new"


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


# --- Dashboard: posts and views per month ----------------------------------------------------------------------------


@respx.mock
async def test_posts_carry_what_the_dashboard_shows(provider: InstagramProvider) -> None:
    media = fixture("instagram/media")
    reel, photo = media["data"][0], media["data"][1]
    reel |= {
        "caption": "\n  Three tricks <b>\nmore",
        "media_url": "https://video.cdninstagram.com/v.mp4",
        "thumbnail_url": "https://scontent.cdninstagram.com/t.jpg",
    }
    photo |= {"media_url": "https://scontent.xx.fbcdn.net/p.jpg", "permalink": "javascript:alert(1)"}
    mock_posts(spec_example, media)
    first, second = (await provider.fetch_content_stats("tok", PROFILE)).posts
    assert (first.format, first.title, first.views, first.likes) == ("REELS", "Three tricks <b>", 20_000, 500)
    assert first.url == "https://www.instagram.com/p/fake/"
    assert first.image_url == "https://scontent.cdninstagram.com/t.jpg"  # the picture, not the video
    assert (second.format, second.title, second.url, second.views) == ("FEED", None, None, None)
    assert second.image_url == "https://scontent.xx.fbcdn.net/p.jpg"


def month_route(answer: Callable[[int, int], httpx.Response]) -> respx.Route:
    def reply(request: httpx.Request) -> httpx.Response:
        return answer(int(request.url.params["since"]), int(request.url.params["until"]))

    return respx.get(f"{API}/{USER}/insights").mock(side_effect=reply)


def total(value: int) -> httpx.Response:
    return httpx.Response(200, json={"data": [{"name": "views", "total_value": {"value": value}}]})


@respx.mock
async def test_views_of_this_month_and_the_last(provider: InstagramProvider) -> None:
    route = month_route(lambda since, until: total(until + 1 - since))  # one view a second shows any gap or overlap
    months = await provider.fetch_monthly_views("tok", PROFILE)
    assert [(item.month.isoformat(), item.views) for item in months] == [
        ("2026-11-01", 30 * 86_400 + 3600),  # in California, where the clocks go back that month
        ("2026-12-01", 22 * 86_400 + 4 * 3600),  # so far
    ]
    params = route.calls.last.request.url.params
    assert (params["metric"], params["period"], params["metric_type"]) == ("views", "day", "total_value")


@respx.mock
async def test_a_month_with_a_missing_part_is_left_out(provider: InstagramProvider) -> None:
    december = int(datetime(2026, 12, 1, 8, tzinfo=NOW.tzinfo).timestamp())  # midnight in California
    empty = httpx.Response(200, json={"data": []})
    month_route(lambda since, _: empty if since > december else total(5))
    assert [item.month.month for item in await provider.fetch_monthly_views("tok", PROFILE)] == [11]


@respx.mock
async def test_an_expired_token_during_monthly_views_means_reconnect(provider: InstagramProvider) -> None:
    month_route(lambda *_: meta_error(400, 190))
    with pytest.raises(ProviderError) as caught:
        await provider.fetch_monthly_views("tok", PROFILE)
    assert caught.value.auth_error


@respx.mock
async def test_old_formats_have_no_name(provider: InstagramProvider) -> None:
    media = fixture("instagram/media")
    media["data"][0]["media_product_type"] = "IGTV"
    mock_posts(spec_example, media)
    first, second = (await provider.fetch_content_stats("tok", PROFILE)).posts
    assert (first.format, second.format) == (None, "FEED")


@respx.mock
async def test_the_first_moment_of_a_month_asks_nothing_impossible() -> None:
    route = month_route(lambda *_: total(5))
    async with create_http_client() as client:
        provider = InstagramProvider(
            ProviderHttp(client, CircuitBreakers(None), sleep=no_sleep),
            app_id="app-id",
            app_secret="app-secret",
            config_id="config-id",
            redirect_uri="https://api.example/callback",
            graph_version="v27.0",
            now=lambda: datetime(2026, 12, 1, 8, 0, 0, 500_000, tzinfo=NOW.tzinfo),
        )
        assert [item.month.month for item in await provider.fetch_monthly_views("tok", PROFILE)] == [11]
    asked = [call.request.url.params for call in route.calls]
    assert all(int(params["since"]) <= int(params["until"]) for params in asked)
