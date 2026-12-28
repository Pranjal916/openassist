"""`ListClaims`: the views of the owner's claims, a cursor page at a time."""

from __future__ import annotations

import pytest

from core.memory.adapters import index as index_mod
from core.memory.adapters.claimrows import SqlClaims
from core.memory.app.list_claims import ListClaims
from core.memory.domain import claimid
from core.memory.domain.claimview import (
    BadCursorError, BadViewError, ClaimView, decode_cursor, encode_cursor, parse_view,
)
from tests.doubles import fresh_db, write_note


def _claim(n: int) -> ClaimView:
    return ClaimView(id=f"c{n}", text=f"claim {n}", source="", path="memory/2026-09-01.md",
                     line=100 - n, day="2026-09-01")


class Stub:
    """A source of ten claims that records what it was asked for."""

    def __init__(self) -> None:
        self.asked: list[tuple] = []

    def page(self, view, q, after, limit):
        self.asked.append((view.name, q, after, limit))
        rows = [_claim(n) for n in range(10) if after is None or _claim(n).key < after]
        return rows[:limit]


def test_a_page_asks_for_one_row_more_than_it_shows_and_names_the_next_only_when_there_is_more():
    stub = Stub()
    page = ListClaims(stub)("recent", "", None, 4)
    assert [c.id for c in page.claims] == ["c0", "c1", "c2", "c3"] and page.next
    assert stub.asked[0][3] == 5
    again = ListClaims(stub)("recent", "", page.next, 4)
    assert [c.id for c in again.claims] == ["c4", "c5", "c6", "c7"]
    last = ListClaims(stub)("recent", "", again.next, 4)
    assert [c.id for c in last.claims] == ["c8", "c9"] and last.next is None


def test_the_last_full_page_has_no_next():
    assert ListClaims(Stub())("recent", "", None, 10).next is None


def test_the_page_size_is_kept_between_one_and_the_cap():
    stub = Stub()
    ListClaims(stub)("recent", "", None, 0)
    ListClaims(stub)("recent", "", None, 10_000)
    assert [a[3] for a in stub.asked] == [2, 101]


def test_the_query_is_trimmed_before_the_source_sees_it():
    stub = Stub()
    ListClaims(stub)("recent", "  vet  ", None, 5)
    assert stub.asked[0][1] == "vet"


@pytest.mark.parametrize("view", ["", "pinned:x", "area", "area:", "person: ", "weekly", "Head"])
def test_a_view_that_is_none_of_the_six_is_refused_before_anything_is_read(view):
    stub = Stub()
    with pytest.raises(BadViewError):
        ListClaims(stub)(view)
    assert not stub.asked


@pytest.mark.parametrize("cursor", ["", "not-a-cursor", "e30", "WyJhIiwgImIiLCAiMSJd"])
def test_a_cursor_this_listing_did_not_issue_is_refused_and_the_empty_one_too(cursor):
    stub = Stub()
    with pytest.raises(BadCursorError):
        ListClaims(stub)("recent", "", cursor)
    assert not stub.asked


def test_a_cursor_round_trips_the_key_of_the_last_claim():
    assert decode_cursor(encode_cursor(_claim(3))) == ("2026-09-01", "memory/2026-09-01.md", 97)


def test_an_area_slug_is_folded_and_a_person_name_is_kept():
    assert parse_view(" area: Money ").arg == "money"
    assert parse_view("person:Dr Marlowe").arg == "Dr Marlowe"


SAID = "you, chat, "
HEAD = f"""# MEMORY

## Pinned
- The vet is Dr Marlowe — [own] {SAID}2026-09-20

## About you
- The NAS is called wrenlow — [own] {SAID}2026-09-23
- Rent is 1900 — [outside] mail, 2026-09-01
- ~~Old fact — {SAID}2026-08-01~~ superseded 2026-08-09
"""


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    write_note("MEMORY.md", HEAD)
    write_note("memory/2026-09-24.md",
               f"# 2026-09-24\n- Ran 5 km — {SAID}2026-09-24\n"
               f"- Booked the vet — [tainted-derived] {SAID}2026-09-24")
    write_note("memory/2026-09-22.md", f"# 2026-09-22\n- Bought oat milk — {SAID}2026-09-22")
    write_note("memory/areas/money.md",
               "---\nas_of: 2026-09-21\n---\n## Claims\n"
               "- Rent is 2000 — curation, from memory/2026-09-21.md, 2026-09-21\n"
               "- Savings are 12000 — [own] curation, from memory/2026-09-20.md, 2026-09-20")
    write_note("memory/people/dana.md", f"# Dana\n- Dana is the vet's niece — {SAID}2026-09-22")
    index_mod.reindex(conn)
    yield conn
    conn.close()


def _texts(conn, view, q="", limit=50):
    return [c.text for c in ListClaims(SqlClaims(conn))(view, q, None, limit).claims]


def test_recent_is_every_live_claim_newest_day_first(mem):
    assert _texts(mem, "recent") == [
        "Booked the vet", "Ran 5 km", "The NAS is called wrenlow", "Dana is the vet's niece",
        "Bought oat milk", "Rent is 2000", "Savings are 12000", "The vet is Dr Marlowe",
        "Rent is 1900"]


def test_pinned_is_the_heads_pinned_section_and_head_is_the_rest_of_it(mem):
    assert _texts(mem, "pinned") == ["The vet is Dr Marlowe"]
    assert _texts(mem, "head") == ["The NAS is called wrenlow", "Rent is 1900"]


def test_an_area_and_a_person_list_their_own_note(mem):
    assert _texts(mem, "area:money") == ["Rent is 2000", "Savings are 12000"]
    assert _texts(mem, "area:Money") == _texts(mem, "area:money")
    assert _texts(mem, "person:Dana") == ["Dana is the vet's niece"]
    assert _texts(mem, "person:dana") == _texts(mem, "person:Dana")


def test_an_area_nobody_wrote_and_a_name_with_no_letter_list_nothing(mem):
    assert _texts(mem, "area:health") == [] and _texts(mem, "person:Nobody") == []
    assert _texts(mem, "person:---") == []


def test_a_superseded_claim_is_in_no_view(mem):
    assert all("Old fact" not in _texts(mem, v) for v in ("recent", "head", "pinned"))


def test_a_query_narrows_a_view_and_a_query_of_no_word_matches_nothing(mem):
    assert _texts(mem, "recent", "vet") == [
        "Booked the vet", "Dana is the vet's niece", "The vet is Dr Marlowe"]
    assert _texts(mem, "area:money", "savings") == ["Savings are 12000"]
    assert _texts(mem, "recent", "?!") == [] and _texts(mem, "recent", "zebra") == []


def test_paging_by_two_walks_every_claim_once_in_the_same_order(mem):
    walk, cursor = [], None
    while True:
        page = ListClaims(SqlClaims(mem))("recent", "", cursor, 2)
        walk += [c.id for c in page.claims]
        if page.next is None:
            break
        cursor = page.next
    every = [c.id for c in ListClaims(SqlClaims(mem))("recent", "", None, 50).claims]
    assert walk == every and len(set(walk)) == 9


def test_a_claim_written_between_pages_is_not_shown_twice_or_skipped(mem):
    first = ListClaims(SqlClaims(mem))("recent", "", None, 3)
    write_note("memory/2026-09-26.md", f"# 2026-09-26\n- A newer line — {SAID}2026-09-26")
    index_mod.reindex(mem)
    rest = ListClaims(SqlClaims(mem))("recent", "", first.next, 50)
    texts = [c.text for c in first.claims + rest.claims]
    assert "A newer line" not in texts and len(texts) == len(set(texts)) == 9


def test_a_listed_claim_carries_the_id_the_index_gave_it_and_its_label(mem):
    [vet] = ListClaims(SqlClaims(mem))("pinned").claims
    assert vet.id == claimid.claim_id("MEMORY.md", "The vet is Dr Marlowe", 0, pinned=True)
    assert (vet.label, vet.kind, vet.pinned, vet.state, vet.tainted) == (
        "own", "head", True, "live", False)
    [rent] = [c for c in ListClaims(SqlClaims(mem))("head").claims if c.text == "Rent is 1900"]
    assert (rent.label, rent.tainted, rent.day) == ("outside", True, "2026-09-01")
    [dana] = ListClaims(SqlClaims(mem))("person:dana").claims
    assert (dana.kind, dana.person, dana.area) == ("person", "dana", None)
    [money, _] = ListClaims(SqlClaims(mem))("area:money").claims
    assert (money.kind, money.area, money.person, money.label) == ("area", "money", None, "")


def _hold(lines: str, days: dict[str, str]) -> None:
    for day, body in days.items():
        write_note(f"memory/{day}.md", f"# {day}\n{body}")
    write_note("PENDING-HEAD.md", "# Pending head changes\n" + lines)


def test_held_reads_the_pending_file_not_the_index(mem):
    day = "2026-09-25"
    src = f"curation, from memory/{day}.md, {day}"
    _hold(f"- promote: The cat is Mochi. — {src}\n"
          f"- promote (tainted-derived): The vet is Dr Marlowe. — {src}\n"
          f"- area money: Rent is 2100. — {src}\n"
          f"- ~~promote: Dropped one. — {src}~~ superseded {day}\n",
          {day: f"- The cat is Mochi — [outside] mail, {day}"})
    index_mod.reindex(mem)
    held = ListClaims(SqlClaims(mem))("held").claims
    assert [(c.text, c.state, c.kind, c.area, c.label, c.line) for c in held] == [
        ("Rent is 2100.", "held", "area", "money", "tainted-derived", 4),
        ("The vet is Dr Marlowe.", "held", "head", None, "tainted-derived", 3),
        ("The cat is Mochi.", "held", "head", None, "outside", 2)]
    assert held[0].path == "PENDING-HEAD.md" and held[0].tainted
    assert len({c.id for c in held}) == 3
    assert not mem.execute("SELECT 1 FROM claims WHERE path = 'PENDING-HEAD.md'").fetchone()


def test_held_pages_and_searches_like_every_other_view(mem):
    day = "2026-09-25"
    src = f"curation, from memory/{day}.md, {day}"
    fruit = ("apple", "banana", "cherry", "damson", "elder")
    _hold("".join(f"- promote: The {f} is held. — {src}\n" for f in fruit),
          {day: f"- The apple is held — [own] you, chat, {day}"})
    listing = ListClaims(SqlClaims(mem))
    first = listing("held", "", None, 2)
    second = listing("held", "", first.next, 2)
    third = listing("held", "", second.next, 2)
    assert [c.text for c in first.claims + second.claims + third.claims] == [
        f"The {f} is held." for f in reversed(fruit)] and third.next is None
    assert [c.text for c in listing("held", "damson").claims] == ["The damson is held."]


def test_held_is_empty_with_no_pending_file(mem):
    assert ListClaims(SqlClaims(mem))("held").claims == []
