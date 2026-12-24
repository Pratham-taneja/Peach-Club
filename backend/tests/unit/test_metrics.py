"""Pure stats calculations (spec section 10.3). The first two tests are the spec's own expected values."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

import pytest

from app.modules.social.metrics import (
    InstagramPost,
    YouTubeVideo,
    latest_eligible,
    mean,
    median,
    parse_iso8601_duration,
    summarize_instagram,
    summarize_youtube,
    with_percentages,
)

REEL = InstagramPost(format="REELS", views=20_000, reach=15_000, interactions=700)
FEED = InstagramPost(format="FEED", views=None, reach=5_000, interactions=300)
SHORT = YouTubeVideo(duration_seconds=45, views=30_000, likes=900, comments=100)
LONG = YouTubeVideo(duration_seconds=12 * 60 + 3, views=10_000, likes=400, comments=100)


def test_instagram_expected_values_from_the_spec() -> None:
    stats = summarize_instagram([REEL, FEED], followers=10_000)
    assert stats.avg_views == 20_000
    assert stats.sample_size == 2
    assert stats.er_by_followers == pytest.approx(0.05)
    assert stats.er_by_reach == pytest.approx(0.05)
    assert stats.er_by_views is None  # YouTube only


def test_youtube_expected_values_from_the_spec() -> None:
    stats = summarize_youtube([SHORT, LONG], subscribers=84_500)
    assert stats.avg_views == 20_000
    assert stats.sample_size == 2
    assert stats.by_format["shorts"]["sample_size"] == 1
    assert stats.by_format["shorts"]["er_by_views"] == pytest.approx(1000 / 30_000)
    assert stats.er_by_views == pytest.approx(1500 / 40_000)
    assert stats.er_by_followers == pytest.approx(750 / 84_500)
    assert stats.er_by_reach is None  # Instagram only


def test_by_format_repeats_the_same_stats_per_format() -> None:
    by_format = summarize_instagram([REEL, FEED], followers=10_000).by_format
    assert by_format["REELS"] == {
        "sample_size": 1,
        "avg_views": 20_000,
        "median_views": 20_000,
        "er_by_followers": pytest.approx(0.07),
        "er_by_reach": pytest.approx(700 / 15_000),
    }
    assert by_format["FEED"]["avg_views"] is None
    assert by_format["FEED"]["er_by_reach"] == pytest.approx(0.06)


def test_formats_without_posts_are_left_out() -> None:
    assert set(summarize_instagram([REEL], followers=10_000).by_format) == {"REELS"}


def test_no_content_gives_unknown_not_zero() -> None:
    for stats in (summarize_instagram([], followers=10_000), summarize_youtube([], subscribers=10)):
        assert stats.sample_size == 0
        assert stats.avg_views is stats.median_views is stats.er_by_followers is None
        assert stats.er_by_reach is stats.er_by_views is None
        assert stats.by_format == {}


@pytest.mark.parametrize("followers", [None, 0])
def test_hidden_or_zero_followers_never_divide(followers: int | None) -> None:
    assert summarize_instagram([REEL], followers).er_by_followers is None
    assert summarize_youtube([SHORT], followers).er_by_followers is None


def test_a_post_without_reach_does_not_inflate_er_by_reach() -> None:
    # Its interactions must leave the numerator too, or the rate would read 0.1 instead of 0.05.
    unknown_reach = InstagramPost(format="FEED", views=None, reach=None, interactions=1000)
    assert summarize_instagram([REEL, FEED, unknown_reach], 10_000).er_by_reach == pytest.approx(0.05)


def test_unknown_interactions_are_ignored_not_counted_as_zero() -> None:
    unknown = InstagramPost(format="FEED", views=None, reach=5_000, interactions=None)
    stats = summarize_instagram([REEL, FEED, unknown], 10_000)
    assert stats.er_by_followers == pytest.approx(0.05)
    assert stats.er_by_reach == pytest.approx(0.05)
    assert stats.sample_size == 3


def test_zero_reach_and_zero_views_never_divide() -> None:
    assert summarize_instagram([InstagramPost("FEED", 0, 0, 0)], 10).er_by_reach is None
    stats = summarize_youtube([YouTubeVideo(10, 0, 0, 0)], 10)
    assert stats.er_by_views is None
    assert stats.avg_views == 0  # a real zero, unlike "unknown"


def test_youtube_hidden_likes_are_unknown_but_disabled_comments_are_zero() -> None:
    hidden_likes = YouTubeVideo(duration_seconds=45, views=1_000_000, likes=None, comments=5)
    stats = summarize_youtube([SHORT, hidden_likes], 84_500)
    assert stats.er_by_views == pytest.approx(1000 / 30_000)
    no_comments = YouTubeVideo(duration_seconds=45, views=1000, likes=50, comments=None)
    assert summarize_youtube([no_comments], 84_500).er_by_views == pytest.approx(0.05)


@pytest.mark.parametrize(("seconds", "expected"), [(180, "shorts"), (181, "long"), (1, "shorts")])
def test_shorts_boundary_is_180_seconds(seconds: int, expected: str) -> None:
    assert set(summarize_youtube([YouTubeVideo(seconds, 1, 1, 1)], 1).by_format) == {expected}


@pytest.mark.parametrize("seconds", [None, 0])
def test_unknown_duration_counts_overall_but_not_as_a_short(seconds: int | None) -> None:
    stats = summarize_youtube([YouTubeVideo(seconds, 100, 1, 1)], 1)
    assert stats.avg_views == 100
    assert stats.by_format == {}


def test_mean_and_median() -> None:
    assert mean([]) is None
    assert median([]) is None
    assert mean([1, 2]) == 1.5
    assert median([100, 1, 2]) == 2
    assert median([4, 1, 2, 3]) == 2.5


def test_percentages_are_sorted_and_sum_to_100() -> None:
    assert with_percentages([("18-24", 1), ("25-34", 3)]) == [
        {"key": "25-34", "value": 3, "pct": 75.0},
        {"key": "18-24", "value": 1, "pct": 25.0},
    ]


def test_percentages_merge_repeated_keys_and_break_ties_by_key() -> None:
    rows = with_percentages([("b", 1), ("a", 1), ("a", 1), ("c", 1)])
    assert [(row["key"], row["value"]) for row in rows] == [("a", 2), ("b", 1), ("c", 1)]


def test_percentages_of_a_known_larger_total() -> None:
    # Instagram returns only the top 45 cities: their share is of the whole audience, not of the listed cities.
    assert with_percentages([("Delhi", 20)], total=100)[0]["pct"] == 20.0
    assert with_percentages([("Delhi", 20)], total=5)[0]["pct"] == 100.0  # never above 100


@pytest.mark.parametrize("rows", [[], [("a", 0)], [("a", -5)]])
def test_percentages_with_nothing_to_show(rows: list[tuple[str, float]]) -> None:
    assert with_percentages(rows) == []


@pytest.mark.parametrize(
    ("text", "seconds"),
    [
        ("PT45S", 45),
        ("PT12M3S", 723),
        ("PT1H", 3600),
        ("PT1H0M1S", 3601),
        ("P1DT2H3M4S", 93784),
        ("P1D", 86400),
        ("P0D", 0),
        ("PT0S", 0),
        ("P1W", 604800),
        ("PT1.5S", 1),
    ],
)
def test_iso8601_durations(text: str, seconds: int) -> None:
    assert parse_iso8601_duration(text) == seconds


@pytest.mark.parametrize("text", ["", "P", "PT", "45", "PT5X", "P1Y", "PT-5S", "PT5S ", None, "P999999999999D"])
def test_unreadable_durations_are_unknown(text: str | None) -> None:
    assert parse_iso8601_duration(text) is None


@dataclass
class Item:
    published_at: datetime


def test_latest_eligible_skips_new_items_sorts_and_limits() -> None:
    now = datetime(2026, 12, 23, 12, tzinfo=UTC)
    ages = [30, 23.9, 24, 100, 50]  # hours, deliberately out of order (pinned posts can come first)
    items = [Item(now - timedelta(hours=age)) for age in ages]
    chosen = latest_eligible(items, now=now, min_age=timedelta(hours=24), limit=3)
    assert [(now - item.published_at) / timedelta(hours=1) for item in chosen] == [24, 30, 50]


def test_a_total_too_large_to_measure_gives_no_percentages() -> None:
    assert with_percentages([("a", 1e308), ("b", 1e308)]) == []  # not "0%" for everyone
