"""Reading titles and links the platforms send: they end up on a page, so nothing odd may pass."""

from __future__ import annotations

import pytest

from app.modules.social.providers.base import MAX_TITLE, as_link, as_title


@pytest.mark.parametrize(
    "link",
    [
        None,
        5,
        "",
        "http://i.ytimg.com/a.jpg",
        "javascript:alert(1)",
        "//i.ytimg.com/a.jpg",
        "https://ytimg.com.evil.example/a.jpg",
        "https://evilytimg.com/a.jpg",
        "https://me@i.ytimg.com/a.jpg",
        "https://i.ytimg.com:8443/a.jpg",
        "https://i.ytimg.com:x/a.jpg",
        "https://[broken",
        "https://i.ytimg.com/" + "a" * 3000,
    ],
)
def test_links_elsewhere_are_dropped(link: object) -> None:
    assert as_link(link, "ytimg.com") is None


def test_links_to_the_platform_stay() -> None:
    assert as_link("https://i.ytimg.com/a.jpg?x=1", "ytimg.com") == "https://i.ytimg.com/a.jpg?x=1"


def test_titles() -> None:
    assert [as_title(value) for value in (None, 7, "", " \n ", "\n o\x00ne \n two")] == [None, None, None, None, "one"]
    long = as_title("a" * 500)
    assert long is not None
    assert (len(long), long[-1]) == (MAX_TITLE, "…")
