"""Creator stats as pure calculations: no I/O, no clock, no settings (spec section 10.3).

Rules that keep the numbers honest:

- **Unknown is not zero.** A value the platform didn't report is ``None`` and is left out of an average. It never
  counts as 0.
- **Ratios use the same posts on both sides.** A post without ``reach`` leaves both the interactions and the reach
  total of ``er_by_reach``.
- Rates are fractions (0.05 means 5%). Percentages in demographics are 0-100.
"""

from __future__ import annotations

import math
import re
import statistics
from collections import defaultdict
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Any, Protocol

INSTAGRAM_FORMATS = ("REELS", "FEED")
# YouTube has no official "is a Short" flag, so this is a heuristic: Shorts can be up to 3 minutes long. A regular
# landscape video of 3 minutes or less is therefore counted as a Short too.
SHORTS_MAX_SECONDS = 180


@dataclass(frozen=True, slots=True)
class InstagramPost:
    format: str  # REELS or FEED
    views: int | None
    reach: int | None
    interactions: int | None  # likes + comments + saves + shares


@dataclass(frozen=True, slots=True)
class YouTubeVideo:
    duration_seconds: int | None
    views: int | None
    likes: int | None  # None when the creator hides likes
    comments: int | None  # None when comments are turned off

    @property
    def interactions(self) -> int | None:
        """Likes + comments. Hidden likes make the total unknown; turned-off comments really are zero."""
        return None if self.likes is None else self.likes + (self.comments or 0)

    @property
    def format(self) -> str | None:
        if not self.duration_seconds:  # missing, or the 0 that YouTube reports for some live broadcasts
            return None
        return "shorts" if self.duration_seconds <= SHORTS_MAX_SECONDS else "long"


@dataclass(frozen=True, slots=True)
class MetricSummary:
    """One ``metric_snapshots`` row's worth of numbers. ``None`` means "unknown"."""

    sample_size: int
    avg_views: float | None = None
    median_views: float | None = None
    er_by_followers: float | None = None
    er_by_reach: float | None = None  # Instagram only
    er_by_views: float | None = None  # YouTube only
    by_format: dict[str, dict[str, Any]] = field(default_factory=dict)  # JSON-ready


def mean(values: Sequence[float]) -> float | None:
    return statistics.fmean(values) if values else None


def median(values: Sequence[float]) -> float | None:
    return statistics.median(values) if values else None


def _ratio(numerator: float | None, denominator: float | None) -> float | None:
    if numerator is None or not denominator:
        return None
    return numerator / denominator


def _rate_over_total(pairs: Iterable[tuple[int | None, int | None]]) -> float | None:
    """``sum(interactions) / sum(total)`` over the posts where both are known."""
    known = [(top, bottom) for top, bottom in pairs if top is not None and bottom is not None]
    return _ratio(sum(top for top, _ in known), sum(bottom for _, bottom in known)) if known else None


def _known(values: Iterable[int | None]) -> list[int]:
    return [value for value in values if value is not None]


def _instagram_stats(posts: Sequence[InstagramPost], followers: int | None) -> dict[str, Any]:
    views = _known(post.views for post in posts)
    return {
        "sample_size": len(posts),
        "avg_views": mean(views),
        "median_views": median(views),
        "er_by_followers": _ratio(mean(_known(post.interactions for post in posts)), followers),
        "er_by_reach": _rate_over_total((post.interactions, post.reach) for post in posts),
    }


def _youtube_stats(videos: Sequence[YouTubeVideo], subscribers: int | None) -> dict[str, Any]:
    views = _known(video.views for video in videos)
    return {
        "sample_size": len(videos),
        "avg_views": mean(views),
        "median_views": median(views),
        "er_by_followers": _ratio(mean(_known(video.interactions for video in videos)), subscribers),
        "er_by_views": _rate_over_total((video.interactions, video.views) for video in videos),
    }


def _summary[T: (InstagramPost, YouTubeVideo)](
    items: Sequence[T], formats: Sequence[str], stats: Callable[[Sequence[T]], dict[str, Any]]
) -> MetricSummary:
    groups = {name: [item for item in items if item.format == name] for name in formats}
    return MetricSummary(**stats(items), by_format={name: stats(group) for name, group in groups.items() if group})


def summarize_instagram(posts: Sequence[InstagramPost], followers: int | None) -> MetricSummary:
    return _summary(posts, INSTAGRAM_FORMATS, lambda group: _instagram_stats(group, followers))


def summarize_youtube(videos: Sequence[YouTubeVideo], subscribers: int | None) -> MetricSummary:
    return _summary(videos, ("shorts", "long"), lambda group: _youtube_stats(group, subscribers))


def with_percentages(rows: Iterable[tuple[str, float]], *, total: float | None = None) -> list[dict[str, Any]]:
    """``[(key, value)]`` as ``[{"key", "value", "pct"}]``, largest first (the ``audience_demographics.data`` shape).

    Percentages are of the listed rows, or of ``total`` when the platform only lists the top entries and the size of
    the whole audience is known. Repeated keys are added up; rows of zero or less are dropped.
    """
    values: defaultdict[str, float] = defaultdict(float)
    for key, value in rows:
        if value > 0:
            values[key] += value
    whole = max(sum(values.values()), total or 0)
    if not math.isfinite(whole):
        return []
    ordered = sorted(values.items(), key=lambda item: (-item[1], item[0]))
    return [{"key": key, "value": _tidy(value), "pct": round(value / whole * 100, 2)} for key, value in ordered]


def _tidy(value: float) -> float | int:
    return int(value) if float(value).is_integer() else round(value, 4)


_DURATION = re.compile(
    r"P(?:(?P<weeks>\d+)W)?(?:(?P<days>\d+)D)?"
    r"(?:T(?:(?P<hours>\d+)H)?(?:(?P<minutes>\d+)M)?(?:(?P<seconds>\d+)(?:\.\d+)?S)?)?"
)


def parse_iso8601_duration(text: str | None) -> int | None:
    """Whole seconds of ``PT12M3S`` or ``P1DT2H``. ``None`` if missing or unreadable (premieres have no duration)."""
    match = _DURATION.fullmatch(text or "")
    if match is None or not any(match.groupdict().values()):
        return None
    parts = {unit: int(amount) for unit, amount in match.groupdict().items() if amount}
    try:
        return int(timedelta(**parts).total_seconds())
    except OverflowError:
        return None


class _Published(Protocol):
    @property
    def published_at(self) -> datetime: ...


def latest_eligible[P: _Published](items: Iterable[P], *, now: datetime, min_age: timedelta, limit: int) -> list[P]:
    """The newest ``limit`` items that are at least ``min_age`` old (younger ones haven't collected their views yet).

    Sorts by date rather than trusting the platform's order: pinned posts can come first.
    """
    settled = [item for item in items if now - item.published_at >= min_age]
    return sorted(settled, key=lambda item: item.published_at, reverse=True)[:limit]
