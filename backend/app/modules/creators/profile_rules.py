"""What creators may write about themselves: pure checks, no I/O (docs/M8-DESIGN.md sections 3, 4 and 4a).

Brands will read these texts later, so contact details are refused. That is a filter, not a guarantee.
"""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Callable, Iterable, Sequence
from typing import Any, NamedTuple
from urllib.parse import parse_qs, urlsplit

from app.core.errors import AppError, ErrorCode
from app.modules.creators.places import city_name

# English, the 22 languages of India's constitution, and three more that many creators work in.
LANGUAGES = {
    "as": "Assamese",
    "bho": "Bhojpuri",
    "bn": "Bengali",
    "brx": "Bodo",
    "doi": "Dogri",
    "en": "English",
    "gu": "Gujarati",
    "bgc": "Haryanvi",
    "hi": "Hindi",
    "kn": "Kannada",
    "ks": "Kashmiri",
    "kok": "Konkani",
    "mai": "Maithili",
    "ml": "Malayalam",
    "mni": "Manipuri",
    "mr": "Marathi",
    "ne": "Nepali",
    "or": "Odia",
    "pa": "Punjabi",
    "raj": "Rajasthani",
    "sa": "Sanskrit",
    "sat": "Santali",
    "sd": "Sindhi",
    "ta": "Tamil",
    "te": "Telugu",
    "ur": "Urdu",
}
MAX_CITY = 60
MAX_LANGUAGES = 5
MIN_TOPIC, MAX_TOPIC = 2, 30
MAX_TOPICS = 8
MAX_STYLE = 160
MAX_BRAND = 60
MAX_BRAND_WORK = 5
FIRST_YEAR = 2005  # the year YouTube started
# The version of the explanation next to "Let brands find me". Change it together with that text: creators who agreed
# to an older one can then be asked again.
DISCOVERY_NOTICE = "2026-12-28"

_JOINERS = "\u200c\u200d"  # Hindi and other Indian scripts need them
_AT = re.compile(r"@\w")
_PHONE = re.compile(r"(?:\d[\s().+/_-]{0,3}){10}")  # \d also matches Hindi digits
_ADDRESS = re.compile(r"https?:|www\.")
_SITE = re.compile(
    r"\b[\w-]+\.(?:com|in|co|net|org|me|io|live|link|bio|ly|gg|shop|store|app|xyz|club|page|site|online|info|tv|ai)\b"
    r"|\byoutu\.be\b"
)
_INSTAGRAM_POST = re.compile(r"/(?:[\w.]+/)?(?:p|reel|reels|tv)/([A-Za-z0-9_-]{5,40})/?")
_YOUTUBE_PATH = re.compile(r"/(?:shorts|live)/([A-Za-z0-9_-]{11})/?")
_YOUTUBE_ID = re.compile(r"[A-Za-z0-9_-]{11}")


class BrandWork(NamedTuple):
    brand: str
    url: str
    year: int


def check_city(raw: str | None) -> str | None:
    city = _text(raw, "city", MAX_CITY)
    return city and city_name(city)


def check_style(raw: str | None) -> str | None:
    return _text(raw, "style", MAX_STYLE)


def check_languages(raw: Iterable[str] | None) -> list[str]:
    """The first one is the creator's main language."""
    picked = list(dict.fromkeys(raw or ()))
    if len(picked) > MAX_LANGUAGES or not LANGUAGES.keys() >= set(picked):
        raise _invalid(f"Pick up to {MAX_LANGUAGES} languages from the list.", "languages")
    return picked


def check_topics(raw: Iterable[str] | None) -> list[str]:
    topics = []
    for item in raw or ():
        topic = _tidy(item).lstrip("#").strip().lower()
        _refuse_contacts(topic, _has_contact, field="topics")
        if not MIN_TOPIC <= len(topic) <= MAX_TOPIC or "," in topic or not _has_words(topic):
            raise _invalid(f"Each topic is a word or a few, {MIN_TOPIC} to {MAX_TOPIC} characters.", "topics")
        topics.append(topic)
    topics = list(dict.fromkeys(topics))
    if len(topics) > MAX_TOPICS:
        raise _invalid(f"Add up to {MAX_TOPICS} topics.", "topics")
    return topics


def check_brand_work(raw: Sequence[tuple[str, str, int]] | None, *, this_year: int) -> list[BrandWork]:
    entries: list[BrandWork] = []
    if raw and len(raw) > MAX_BRAND_WORK:
        raise _invalid(f"Add up to {MAX_BRAND_WORK} brands.", "brand_work")
    for i, (raw_brand, raw_url, year) in enumerate(raw or ()):
        brand = _tidy(raw_brand)
        # "Booking.com" is a brand, so names of websites are fine here.
        _refuse_contacts(brand, _has_address_or_number, field="brand_work", entry=i, part="brand")
        if len(brand) > MAX_BRAND or not _has_words(brand):
            raise _invalid(f"Give the brand's name, up to {MAX_BRAND} characters.", "brand_work", entry=i, part="brand")
        url = post_link(raw_url)
        if url is None:
            raise _invalid("Paste the link of a post on Instagram or YouTube.", "brand_work", entry=i, part="url")
        if any(url == other.url for other in entries):
            raise _invalid("This post is in the list twice.", "brand_work", entry=i, part="url")
        if not FIRST_YEAR <= year <= this_year:
            raise _invalid(f"Pick a year from {FIRST_YEAR} to {this_year}.", "brand_work", entry=i, part="year")
        entries.append(BrandWork(brand, url, year))
    return entries


def check_notice(raw: str | None) -> str | None:
    """The version of the explanation the creator agreed to, or None to stay hidden."""
    if raw is not None and raw != DISCOVERY_NOTICE:
        raise _invalid("This page is out of date. Please reload it first.", "discoverable_notice")
    return raw


def post_link(raw: str) -> str | None:
    """The one plain address of an Instagram or YouTube post, without tracking parts. None for anything else."""
    typed = raw.strip()
    try:
        url = urlsplit(typed if "://" in typed else f"https://{typed}")
        plain = url.scheme in {"http", "https"} and url.port is None and url.username is None
        host = (url.hostname or "").removeprefix("www.").removeprefix("m.")
    except ValueError:
        return None
    if not plain:
        return None
    if host == "instagram.com":
        post = _INSTAGRAM_POST.fullmatch(url.path)
        return post and f"https://www.instagram.com/p/{post[1]}/"  # Reels open there too
    video = ""
    if host == "youtu.be":
        video = url.path.strip("/")
    elif host == "youtube.com" and url.path == "/watch":
        video = parse_qs(url.query).get("v", [""])[0]
    elif host == "youtube.com" and (path := _YOUTUBE_PATH.fullmatch(url.path)):
        video = path[1]
    return f"https://www.youtube.com/watch?v={video}" if _YOUTUBE_ID.fullmatch(video) else None


def _text(raw: str | None, field: str, longest: int) -> str | None:
    text = _tidy(raw or "")
    if not text:
        return None
    _refuse_contacts(text, _has_contact, field=field)
    if len(text) > longest or not _has_words(text):
        raise _invalid(f"Use words, up to {longest} characters.", field)
    return text


def _tidy(raw: str) -> str:
    """One line with single spaces, one form for each letter, and nothing invisible that could disguise the text."""
    text = "".join(
        " " if char.isspace() else char
        for char in unicodedata.normalize("NFC", raw)
        if char.isspace() or char in _JOINERS or not unicodedata.category(char).startswith("C")
    )
    return " ".join(text.split())


def _has_words(text: str) -> bool:
    return any(char.isalnum() for char in text)


def _plain(text: str) -> str:
    """For looking only: wide letters made normal, joiners gone."""
    return unicodedata.normalize("NFKC", text).translate(dict.fromkeys(map(ord, _JOINERS))).casefold()


def _has_address_or_number(text: str) -> bool:
    plain = _plain(text)
    return any(pattern.search(plain) for pattern in (_AT, _PHONE, _ADDRESS))


def _has_contact(text: str) -> bool:
    return _has_address_or_number(text) or _SITE.search(_plain(text)) is not None


def _refuse_contacts(text: str, found: Callable[[str], bool], **where: Any) -> None:
    if found(text):
        raise AppError(
            ErrorCode.CONTACT_DETAILS,
            "Please leave out links, @names, email addresses and phone numbers.",
            details=where,
        )


def _invalid(message: str, field: str, **where: Any) -> AppError:
    return AppError(ErrorCode.INVALID_PROFILE, message, details={"field": field} | where)
