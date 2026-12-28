"""The estimate of the next months' views."""

from __future__ import annotations

import random

import pytest

from app.modules.social.projection import project


@pytest.mark.parametrize("views", [[], [900] * 5, [0] * 12, [0, 0, 0, 5, 6, 7, 8, 9]])
def test_no_estimate_with_fewer_than_six_months_of_views(views: list[int]) -> None:
    assert project(views) is None


def test_steady_growth_follows_the_trend_but_flattens() -> None:
    views = [10_000 + 2_000 * month for month in range(12)]  # the last one is 32,000
    projection = project(views)
    assert projection is not None
    assert projection.basis == "trend"
    first, second = projection.months
    assert 31_000 < first.views < 34_000
    assert first.views < second.views < 36_000  # a straight line would say 36,000


def test_views_without_a_direction_repeat_the_recent_average() -> None:
    projection = project([100, 200, 100, 200, 100, 200, 100, 200, 100])
    assert projection is not None
    assert projection.basis == "average"
    assert [month.views for month in projection.months] == [133, 133]


def test_a_shrinking_channel_never_goes_below_zero() -> None:
    projection = project([90_000, 40_000, 15_000, 5_000, 1_000, 200, 20, 1])
    assert projection is not None
    assert all(month.low >= 0 and month.views >= 0 for month in projection.months)


def test_the_range_is_wider_for_an_erratic_channel_and_further_ahead() -> None:
    calm, wild = project([1000, 1010, 990, 1005, 995, 1000, 1002]), project([1000, 4000, 200, 3000, 100, 5000, 900])
    assert calm is not None
    assert wild is not None
    widths = [[month.high - month.low for month in item.months] for item in (calm, wild)]
    assert widths[0][0] < widths[1][0]
    assert all(near <= far for near, far in widths)
    assert calm.months[0].low < calm.months[0].views < calm.months[0].high  # never "certain"


def test_on_made_up_channels_the_range_holds_and_the_estimate_beats_repeating_the_average() -> None:
    """Growing, flat and shrinking channels with noise: the real next month against the estimate."""
    source = random.Random(7)  # noqa: S311
    inside, ours, plain = 0, 0.0, 0.0
    rounds = 600
    for _ in range(rounds):
        level, growth = source.uniform(5_000, 500_000), source.choice([0.95, 1.0, 1.05, 1.1])
        months = [round(level * growth**i * source.lognormvariate(0, 0.12)) for i in range(15)]
        projection = project(months[:-1])
        assert projection is not None
        guess, truth = projection.months[0], months[-1]
        inside += guess.low <= truth <= guess.high
        ours += abs(guess.views - truth) / truth
        plain += abs(sum(months[-4:-1]) / 3 - truth) / truth
    assert 0.70 < inside / rounds < 0.95
    assert ours < plain
