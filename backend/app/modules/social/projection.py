"""A small, explainable estimate of the next months' views. Pure calculations: no I/O, no clock.

Two candidates are compared on the creator's own past, each month predicted only from the months before it:

- ``average``: the mean of the last three months, repeated.
- ``trend``: Holt's method with a damped trend. Newer months weigh more, and growth flattens out instead of running on.

The trend is used only where it was clearly closer than the average. The range comes from how wrong the chosen method
was, so an erratic channel gets a wide one. With fewer than six full months there is no estimate at all.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal

MIN_MONTHS = 6
MONTHS_AHEAD = 2
FIRST_TEST = 3  # months a method sees before its first prediction is judged

LEVEL, TREND, DAMPING = 0.5, 0.3, 0.8
MUST_BEAT_BY = 0.95  # the trend's error has to be at least 5% smaller
RANGE = 1.28  # standard errors either side: about 80% if errors were normal
MIN_ERROR = 0.05  # of the estimate: a smooth past doesn't make the future certain

Basis = Literal["trend", "average"]
Method = Callable[[Sequence[float], int], list[float]]


@dataclass(frozen=True, slots=True)
class Estimate:
    views: int
    low: int
    high: int


@dataclass(frozen=True, slots=True)
class Projection:
    basis: Basis
    months: list[Estimate]  # the months after the last one given, in order


def project(views: Sequence[int]) -> Projection | None:
    """``views``: full months without gaps, oldest first."""
    started = next((i for i, value in enumerate(views) if value > 0), len(views))
    past = [float(value) for value in views[started:]]  # months before the channel had any views say nothing
    if len(past) < MIN_MONTHS:
        return None
    methods: dict[Basis, Method] = {"average": _average, "trend": _damped_trend}
    errors = {name: _past_errors(method, past) for name, method in methods.items()}
    better = _typical(errors["trend"][0]) < MUST_BEAT_BY * _typical(errors["average"][0])
    basis: Basis = "trend" if better else "average"
    estimates = []
    for ahead, value in enumerate(methods[basis](past, MONTHS_AHEAD)):
        # Two months ahead is never treated as more certain than one, whatever the few tests happened to say.
        error = max(_typical(tested) for tested in errors[basis][: ahead + 1])
        spread = RANGE * max(error, MIN_ERROR * value)
        estimates.append(Estimate(round(value), max(0, math.floor(value - spread)), math.ceil(value + spread)))
    return Projection(basis, estimates)


def _average(past: Sequence[float], ahead: int) -> list[float]:
    return [statistics.fmean(past[-3:])] * ahead


def _damped_trend(past: Sequence[float], ahead: int) -> list[float]:
    level, trend = past[0], past[1] - past[0]
    for value in past[1:]:
        expected = level + DAMPING * trend
        new_level = LEVEL * value + (1 - LEVEL) * expected
        trend = TREND * (new_level - level) + (1 - TREND) * DAMPING * trend
        level = new_level
    result, step = [], 0.0
    for month in range(1, ahead + 1):
        step += DAMPING**month
        result.append(max(0.0, level + step * trend))
    return result


def _past_errors(method: Method, past: Sequence[float]) -> list[list[float]]:
    """Per month ahead: how far off the method would have been, using only what was known at the time."""
    errors: list[list[float]] = [[] for _ in range(MONTHS_AHEAD)]
    for known in range(FIRST_TEST, len(past)):
        for ahead, guess in enumerate(method(past[:known], MONTHS_AHEAD)):
            if known + ahead < len(past):
                errors[ahead].append(past[known + ahead] - guess)
    return errors


def _typical(errors: Sequence[float]) -> float:
    return math.sqrt(statistics.fmean(error * error for error in errors))
