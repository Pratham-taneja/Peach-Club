"""What creators may write about themselves (docs/M8-DESIGN.md sections 3 and 4a)."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from app.core.errors import AppError, ErrorCode
from app.modules.creators import places
from app.modules.creators import profile_rules as rules

PAGE = Path(__file__).parents[3] / "frontend/welcome/index.html"


def refused(error: pytest.ExceptionInfo[AppError]) -> tuple[ErrorCode, str]:
    return error.value.code, error.value.details["field"]


# --- City ---


@pytest.mark.parametrize(
    ("typed", "saved"),
    [
        ("Mumbai", "Mumbai"),
        ("  bombay ", "Mumbai"),
        ("BANGALORE", "Bengaluru"),
        ("Bengaluru,  Karnataka", "Bengaluru"),
        ("Mumbai, India", "Mumbai"),
        ("Gurgaon", "Gurugram"),
        ("aurangabad, bihar", "Aurangabad, Bihar"),
        ("Aurangabad, Maharashtra", "Chhatrapati Sambhajinagar"),
        ("Aurangabad", "Aurangabad"),  # which one? Kept as typed
        ("Udaipur, Tripura", "Udaipur, Tripura"),  # not the one in Rajasthan
        ("Dehu  Road", "Dehu Road"),  # unknown: kept, tidied
        ("मुंबई", "मुंबई"),
        ("", None),
        ("   ", None),
        (None, None),
    ],
)
def test_city(typed: str | None, saved: str | None) -> None:
    assert rules.check_city(typed) == saved


def test_every_suggested_city_is_saved_as_it_is_shown() -> None:
    options = re.findall(
        r'<option value="([^"]+)"', _between(PAGE.read_text(), '<datalist id="cities">', "</datalist>")
    )
    assert len(options) > 50
    assert options == sorted(places.CITIES)
    assert [rules.check_city(name) for name in options] == options


# --- Languages ---


def test_languages_keep_their_order_and_lose_doubles() -> None:
    assert rules.check_languages(["mr", "hi", "mr"]) == ["mr", "hi"]
    assert rules.check_languages(None) == []


@pytest.mark.parametrize("languages", [["klingon"], ["Hindi"], ["hi", "en", "mr", "ta", "te", "bn"]])
def test_languages_refused(languages: list[str]) -> None:
    with pytest.raises(AppError) as error:
        rules.check_languages(languages)
    assert refused(error) == (ErrorCode.INVALID_PROFILE, "languages")


def test_the_page_offers_exactly_our_languages() -> None:
    options = re.findall(
        r'<option value="(\w+)">([^<]+)<', _between(PAGE.read_text(), 'id="language-add"', "</select>")
    )
    assert dict(options) == rules.LANGUAGES


# --- Topics and style ---


def test_topics_are_tidied() -> None:
    assert rules.check_topics([" Street  Food", "#sunglasses", "street food", "चाय"]) == [
        "street food",
        "sunglasses",
        "चाय",
    ]
    assert rules.check_topics(None) == []


@pytest.mark.parametrize("topics", [["x"], ["y" * 31], ["a, b"], ["!!"], [f"topic {i}" for i in range(9)]])
def test_topics_refused(topics: list[str]) -> None:
    with pytest.raises(AppError) as error:
        rules.check_topics(topics)
    assert refused(error) == (ErrorCode.INVALID_PROFILE, "topics")


@pytest.mark.parametrize(
    "text",
    [
        "24/7 vlogs, 100% desi",
        "Reviews since 2019-2024, node.js and e.g. gadgets",
        "Food @ home, honest & loud",
        "Phones under ₹15,000. Also 4K 60fps",
        "क्ष‍त्रिय स्टाइल",  # with a joiner, which Hindi needs
    ],
)
def test_ordinary_text_is_kept(text: str) -> None:
    assert rules.check_style(text) == text


def test_style_is_one_tidy_line() -> None:
    assert rules.check_style("Warm\nand\u202e  funny\x00 ") == "Warm and funny"
    assert rules.check_style("e\u0301") == "\u00e9"  # one form for the same letter
    assert rules.check_style(" ") is None
    with pytest.raises(AppError) as error:
        rules.check_style("x" * 161)
    assert refused(error) == (ErrorCode.INVALID_PROFILE, "style")


CONTACTS = [
    "mail asha@example.com",
    "insta @asha.demo",
    "\uff20asha",  # a wide @
    "call 98765 43210",
    "+91-98765-43210",
    "९८७६५४३२१०",
    "9\u200d8\u200d7\u200d6\u200d5\u200d4\u200d3\u200d2\u200d1\u200d0",
    "see https://example.org",
    "www.example",
    "example.com",
    "Peachclub.LIVE/asha",
    "wa.me/123",
    "youtu.be/x",
]


@pytest.mark.parametrize("text", CONTACTS)
def test_contact_details_are_refused_everywhere(text: str) -> None:
    for field, check in (("style", rules.check_style), ("city", rules.check_city)):
        with pytest.raises(AppError) as error:
            check(text)
        assert refused(error) == (ErrorCode.CONTACT_DETAILS, field)
    with pytest.raises(AppError) as error:
        rules.check_topics([text])
    assert refused(error) == (ErrorCode.CONTACT_DETAILS, "topics")


# --- Past brand work ---


@pytest.mark.parametrize(
    ("typed", "saved"),
    [
        ("https://www.instagram.com/reel/DAbc_1-xYz/?igsh=abc", "https://www.instagram.com/p/DAbc_1-xYz/"),
        ("instagram.com/p/DAbc_1-xYz", "https://www.instagram.com/p/DAbc_1-xYz/"),
        ("https://instagram.com/asha.demo/reel/DAbc_1-xYz/", "https://www.instagram.com/p/DAbc_1-xYz/"),
        ("https://youtu.be/dQw4w9WgXcQ?si=abc", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
        ("http://m.youtube.com/watch?app=desktop&v=dQw4w9WgXcQ&t=3", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
        (" https://www.youtube.com/shorts/dQw4w9WgXcQ ", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
        ("https://www.youtube.com/live/dQw4w9WgXcQ", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
    ],
)
def test_post_links_get_one_plain_form(typed: str, saved: str) -> None:
    (work,) = rules.check_brand_work([("Example Eyewear", typed, 2025)], this_year=2026)
    assert work == ("Example Eyewear", saved, 2025)


@pytest.mark.parametrize(
    "url",
    [
        "",
        "https://www.instagram.com/asha.demo/",
        "https://www.instagram.com/stories/asha/123/",
        "https://www.youtube.com/@asha",
        "https://www.youtube.com/watch?v=short",
        "https://instagram.com.evil.example/p/DAbc_1-xYz/",
        "https://evil.example/https://youtu.be/dQw4w9WgXcQ",
        "https://user@youtu.be/dQw4w9WgXcQ",
        "https://youtu.be:8443/dQw4w9WgXcQ",
        "javascript:alert(1)//youtu.be/dQw4w9WgXcQ",
        "https://[youtu.be/dQw4w9WgXcQ",
    ],
)
def test_other_links_are_refused(url: str) -> None:
    with pytest.raises(AppError) as error:
        rules.check_brand_work([("Fine", "https://youtu.be/dQw4w9WgXcQ", 2025), ("Brand", url, 2025)], this_year=2026)
    assert error.value.code is ErrorCode.INVALID_PROFILE
    assert error.value.details == {"field": "brand_work", "entry": 1, "part": "url"}


@pytest.mark.parametrize("brand", ["Booking.com", "Lenskart.com", "boAt", "Levi's 501", "H&M", "Cars24"])
def test_brands_may_be_named_like_a_website(brand: str) -> None:
    assert rules.check_brand_work([(brand, "https://youtu.be/dQw4w9WgXcQ", 2005)], this_year=2026)[0][0] == brand


@pytest.mark.parametrize(
    ("brand", "year", "code", "part"),
    [
        ("", 2025, ErrorCode.INVALID_PROFILE, "brand"),
        ("x" * 61, 2025, ErrorCode.INVALID_PROFILE, "brand"),
        ("Fine", 2004, ErrorCode.INVALID_PROFILE, "year"),
        ("Fine", 2027, ErrorCode.INVALID_PROFILE, "year"),
        ("deals@example.com", 2025, ErrorCode.CONTACT_DETAILS, "brand"),
        ("98765 43210", 2025, ErrorCode.CONTACT_DETAILS, "brand"),
        ("https://example.com", 2025, ErrorCode.CONTACT_DETAILS, "brand"),
    ],
)
def test_brand_work_refused(brand: str, year: int, code: ErrorCode, part: str) -> None:
    with pytest.raises(AppError) as error:
        rules.check_brand_work([(brand, "https://youtu.be/dQw4w9WgXcQ", year)], this_year=2026)
    assert error.value.code is code
    assert error.value.details == {"field": "brand_work", "entry": 0, "part": part}


def test_brand_work_is_limited_and_has_each_post_once() -> None:
    def entry(i: int) -> tuple[str, str, int]:
        return ("Brand", f"https://youtu.be/dQw4w9WgXc{i}", 2025)

    assert len(rules.check_brand_work([entry(i) for i in range(5)], this_year=2026)) == 5
    with pytest.raises(AppError):
        rules.check_brand_work([entry(i) for i in range(6)], this_year=2026)
    with pytest.raises(AppError) as error:
        rules.check_brand_work([entry(1), ("Other", "youtube.com/shorts/dQw4w9WgXc1", 2024)], this_year=2026)
    assert error.value.details == {"field": "brand_work", "entry": 1, "part": "url"}


# --- "Let brands find me" ---


def test_only_the_explanation_we_show_now_can_be_agreed_to() -> None:
    assert rules.check_notice(None) is None
    assert rules.check_notice(rules.DISCOVERY_NOTICE) == rules.DISCOVERY_NOTICE
    with pytest.raises(AppError) as error:
        rules.check_notice("2020-01-01")
    assert refused(error) == (ErrorCode.INVALID_PROFILE, "discoverable_notice")
    assert f'data-notice="{rules.DISCOVERY_NOTICE}"' in PAGE.read_text()


def _between(text: str, start: str, end: str) -> str:
    return text.split(start, 1)[1].split(end, 1)[0]
