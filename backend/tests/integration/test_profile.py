"""What creators tell us about themselves, over HTTP against real Postgres (docs/M8-DESIGN.md sections 3 to 5)."""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any

import asyncpg
import httpx
import pytest

from app.modules.creators.profile_rules import DISCOVERY_NOTICE
from tests.site_support import CSRF, World, error_code, new_browser, person

EMPTY = {
    "city": None,
    "languages": [],
    "topics": [],
    "style": None,
    "brand_work": [],
    "discoverable": False,
    "discoverable_since": None,
}
VIDEO = "https://www.youtube.com/watch?v=dQw4w9WgXc"  # plus one character


def save(world: World, **fields: Any) -> httpx.Response:
    return world.client.patch("/api/v1/me/profile", json=fields, headers=CSRF)


def work(i: int, brand: str = "Example Eyewear", year: int = 2025) -> dict[str, Any]:
    return {"brand": brand, "url": f"{VIDEO}{i}", "year": year}


def creator_id(world: World) -> Any:
    return world.sql("SELECT id FROM creators WHERE handle = $1", world.me().json()["handle"])[0]["id"]


def check_all(world: World) -> None:
    """What the team does by hand."""
    world.sql("UPDATE brand_work SET checked_at = now() WHERE creator_id = $1", creator_id(world))


def test_a_profile_starts_empty_and_is_saved_field_by_field(world: World) -> None:
    world.sign_up(person())
    assert world.me().json()["profile"] == EMPTY

    first = save(world, city="bombay", languages=["hi", "en"], topics=["Street Food"], style="Warm  and funny")
    assert first.status_code == 200, first.text
    saved = EMPTY | {"city": "Mumbai", "languages": ["hi", "en"], "topics": ["street food"], "style": "Warm and funny"}
    assert first.json() == world.me().json()["profile"] == saved

    assert save(world, style=None).json() == saved | {"style": None}  # the rest stays
    assert save(world, languages=[], topics=None, city="").json() == EMPTY


def test_saving_nothing_changes_nothing(world: World) -> None:
    world.sign_up(person())
    assert save(world).json() == EMPTY
    assert not world.sql("SELECT 1 FROM creator_profiles WHERE creator_id = $1", creator_id(world))


@pytest.mark.parametrize(
    ("fields", "code", "details"),
    [
        ({"city": "call 98765 43210"}, "contact_details", {"field": "city"}),
        ({"languages": ["klingon"]}, "invalid_profile", {"field": "languages"}),
        (
            {"brand_work": [work(1), work(2, year=1999)]},
            "invalid_profile",
            {"field": "brand_work", "entry": 1, "part": "year"},
        ),
        ({"discoverable_notice": "2020-01-01"}, "invalid_profile", {"field": "discoverable_notice"}),
    ],
)
def test_nothing_is_saved_when_one_field_is_wrong(
    world: World, fields: dict[str, Any], code: str, details: dict[str, Any]
) -> None:
    world.sign_up(person())
    answer = save(world, **({"style": "Fine"} | fields))
    assert (answer.status_code, error_code(answer)) == (400, code)
    assert answer.json()["error"]["details"] == details
    assert world.me().json()["profile"] == EMPTY


@pytest.mark.parametrize(
    "fields",
    [
        {"checked": True},
        {"handle": "new-handle"},
        {"discoverable": True},  # only together with the explanation they saw
        {"brand_work": [work(1) | {"checked": True}]},
        {"style": "x" * 5000},
        {"topics": ["fine"] * 500},
    ],
)
def test_unknown_and_oversized_input_is_refused(world: World, fields: dict[str, Any]) -> None:
    world.sign_up(person())
    answer = save(world, **fields)
    assert (answer.status_code, error_code(answer)) == (422, "validation_error")


def test_broken_characters_are_no_server_error(world: World) -> None:
    world.sign_up(person())
    headers = CSRF | {"Content-Type": "application/json"}
    for body in (rb'{"style": "a\ud800"}', rb'{"city": "a\u0000"}'):
        answer = world.client.patch("/api/v1/me/profile", content=body, headers=headers)
        assert answer.status_code in {200, 422}, answer.text


def test_only_logged_in_and_from_our_pages(world: World) -> None:
    assert error_code(save(world, city="Pune")) == "not_authenticated"
    world.sign_up(person())
    assert world.client.patch("/api/v1/me/profile", json={"city": "Pune"}).status_code == 403


def test_creators_only_see_and_change_their_own(world: World) -> None:
    world.sign_up(person())
    save(world, city="Pune", brand_work=[work(1)])
    other = new_browser(world)
    other.sign_up(person())
    assert save(other, city="Delhi", brand_work=[work(1, "Another Brand")]).json()["city"] == "Delhi"
    mine = world.me().json()["profile"]
    assert (mine["city"], [w["brand"] for w in mine["brand_work"]]) == ("Pune", ["Example Eyewear"])


# --- Past brand work ---


def test_brand_work_starts_unchecked_and_only_changes_need_a_new_check(world: World) -> None:
    world.sign_up(person())
    entries = [work(1), work(2, "Booking.com"), work(3)]
    answer = save(world, brand_work=entries).json()["brand_work"]
    assert answer == [entry | {"checked": False} for entry in entries]
    check_all(world)

    changed = [work(3), work(1, year=2024), work(2, "Booking.com"), work(4)]  # moved, year changed, moved, new
    answer = save(world, brand_work=changed).json()["brand_work"]
    assert answer == [entry | {"checked": entry in (changed[0], changed[2])} for entry in changed]

    save(world, city="Pune")  # without brand work: it stays
    assert world.me().json()["profile"]["brand_work"] == answer
    assert save(world, brand_work=[]).json()["brand_work"] == []


def test_an_entry_taken_out_and_added_again_needs_a_new_check(world: World) -> None:
    world.sign_up(person())
    save(world, brand_work=[work(1)])
    check_all(world)
    save(world, brand_work=[])
    assert save(world, brand_work=[work(1)]).json()["brand_work"] == [work(1) | {"checked": False}]


def test_saving_twice_at_once(world: World) -> None:
    """Two tabs: neither fails, other fields survive, and the list is one of the two, never a mix."""
    world.sign_up(person())
    lists = [[work(1), work(2)], [work(2, "Other"), work(3), work(4)]]
    for _ in range(5):
        save(world, brand_work=[])
        with ThreadPoolExecutor(2) as pool:
            jobs = [
                pool.submit(save, world, city="Pune", brand_work=lists[0]),
                pool.submit(save, world, style="Funny", brand_work=lists[1]),
            ]
            assert [job.result().status_code for job in jobs] == [200, 200]
        profile = world.me().json()["profile"]
        assert (profile["city"], profile["style"]) == ("Pune", "Funny")
        assert profile["brand_work"] in [[entry | {"checked": False} for entry in entries] for entries in lists]


# --- "Let brands find me" ---


def test_being_found_is_the_creators_choice(world: World) -> None:
    world.sign_up(person())
    save(world, city="Pune", languages=["hi"])
    assert world.me().json()["profile"]["discoverable"] is False

    on = save(world, discoverable_notice=DISCOVERY_NOTICE).json()
    assert on["discoverable"] is True
    again = save(world, discoverable_notice=DISCOVERY_NOTICE, city="Delhi").json()
    assert again["discoverable_since"] == on["discoverable_since"]  # the day they first agreed

    # They agreed to an older explanation: agreeing to today's is a new agreement.
    world.sql(
        "UPDATE creator_profiles SET discoverable_notice = '2020-01-01', discoverable_since = '2020-01-01' "
        "WHERE creator_id = $1",
        creator_id(world),
    )
    assert save(world, discoverable_notice=DISCOVERY_NOTICE).json()["discoverable_since"] > "2026"

    off = save(world, discoverable_notice=None).json()
    assert (off["discoverable"], off["discoverable_since"]) == (False, None)


# --- Database ---


def test_everything_goes_with_the_creator(world: World) -> None:
    world.sign_up(person())
    save(world, city="Pune", brand_work=[work(1)])
    mine = creator_id(world)
    world.sql("DELETE FROM creators WHERE id = $1", mine)
    for table in ("creator_profiles", "brand_work"):
        assert not world.sql(f"SELECT 1 FROM {table} WHERE creator_id = $1", mine)  # noqa: S608 - our own names


@pytest.mark.parametrize(
    "change",
    [
        "languages = '{a,b,c,d,e,f}'",
        "topics = '{a,b,c,d,e,f,g,h,i}'",
        "city = ''",
        "city = repeat('x', 61)",
        "style = repeat('x', 161)",
        "discoverable_since = now()",
        "discoverable_notice = 'x'",
    ],
)
def test_the_database_repeats_the_limits(world: World, change: str) -> None:
    world.sign_up(person())
    save(world, city="Pune")
    with pytest.raises(asyncpg.CheckViolationError):
        world.sql(f"UPDATE creator_profiles SET {change} WHERE creator_id = $1", creator_id(world))  # noqa: S608


@pytest.mark.parametrize("change", ["position = 5", "position = -1", "year = 2004", "brand = ''", "url = 'http://x'"])
def test_the_database_repeats_the_limits_of_brand_work(world: World, change: str) -> None:
    world.sign_up(person())
    save(world, brand_work=[work(1)])
    with pytest.raises(asyncpg.CheckViolationError):
        world.sql(f"UPDATE brand_work SET {change} WHERE creator_id = $1", creator_id(world))  # noqa: S608
