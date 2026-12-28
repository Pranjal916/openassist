"""A claim's id hashes where it stands and what it says: stable while a note grows around it."""

from __future__ import annotations

import pytest

from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory.domain import claimid
from tests.doubles import fresh_db, write_note

DAY = "2026-09-23"
SAID = f"you, chat, {DAY}"
NAS = "The NAS is called wrenlow"


def test_the_id_is_sixteen_hex_characters_and_the_same_every_time():
    first = claimid.claim_id("memory/2026-09-23.md", NAS, 0)
    assert first == claimid.claim_id("memory/2026-09-23.md", NAS, 0)
    assert len(first) == 16 and int(first, 16) >= 0


def test_an_id_survives_lines_added_above_it():
    path = "memory/2026-09-23.md"
    before = claimid.claim_ids(path, [NAS, "The vet is Dr Marlowe"])
    after = claimid.claim_ids(path, ["Rent is due on the first", NAS, "The vet is Dr Marlowe"])
    assert after[1:] == before


def test_a_repeated_line_has_an_id_of_its_own():
    one, two, other = claimid.claim_ids("MEMORY.md", [NAS, NAS, "The vet is Dr Marlowe"])
    assert len({one, two, other}) == 3


def test_the_nth_copy_is_counted_among_every_line_of_the_note():
    assert claimid.claim_ids("MEMORY.md", [NAS, "x", NAS])[2] == claimid.claim_id("MEMORY.md", NAS, 1)


def test_a_move_gives_the_claim_a_new_id():
    assert claimid.claim_id("memory/areas/home.md", NAS, 0) != claimid.claim_id(
        "memory/areas/money.md", NAS, 0)


def test_an_edit_gives_the_claim_a_new_id_but_a_respaced_line_keeps_it():
    assert claimid.claim_id("MEMORY.md", NAS, 0) != claimid.claim_id("MEMORY.md", NAS + "!", 0)
    assert claimid.claim_id("MEMORY.md", NAS, 0) == claimid.claim_id(
        "MEMORY.md", "  The NAS   is called\twrenlow ", 0)
    assert claimid.claim_id("MEMORY.md", NAS, 0) != claimid.claim_id(
        "MEMORY.md", NAS.upper(), 0)


@pytest.mark.parametrize("path,kind,area,person", [
    ("MEMORY.md", "head", "", ""),
    ("PERSONA.md", "persona", "", ""),
    ("memory/2026-09-23.md", "day", "", ""),
    ("memory/people/dr-marlowe.md", "person", "", "dr-marlowe"),
    ("memory/areas/money.md", "area", "money", ""),
    ("memory/areas/notes/deep.md", "note", "", ""),
    ("memory/2026-9-3.md", "note", "", ""),
    ("projects/x.md", "note", "", ""),
])
def test_a_note_path_names_its_kind_area_and_person(path, kind, area, person):
    assert (claimid.kind_of(path), claimid.area_of(path), claimid.person_of(path)) == (
        kind, area, person)


def test_only_the_head_has_pins():
    text = "# MEMORY\n## Pinned\n- a — x"
    assert claimid.pins_of("MEMORY.md", text) == frozenset({3})
    assert claimid.pins_of("memory/areas/money.md", text) == frozenset()


def test_the_folder_names_the_domain_restates_are_the_folders():
    assert (claimid.AREAS_DIR, claimid.PEOPLE_DIR) == (folder.AREAS_DIR, folder.PEOPLE_DIR)


def test_a_pin_is_numbered_among_the_pins_and_never_takes_the_id_of_the_line_it_copies():
    body = claimid.claim_ids("MEMORY.md", ["x", NAS])
    with_pins = claimid.claim_ids("MEMORY.md", [NAS, NAS, "x", NAS], [True, True, False, False])
    assert with_pins[2:] == body and len({*with_pins}) == 4
    assert with_pins[0] == claimid.claim_id("MEMORY.md", NAS, 0, pinned=True) != body[1]
    assert with_pins[1] == claimid.claim_id("MEMORY.md", NAS, 1, pinned=True)


def test_pinned_lines_are_the_lines_under_the_pinned_heading_to_the_next_heading():
    text = "# MEMORY\n## Pinned\n- a — x\n\n- b — x\n## Other\n- c — x\n## pinned\n- d — x"
    assert claimid.pinned_lines(text) == frozenset({3, 4, 5, 9})
    assert claimid.pinned_lines("# MEMORY\n- a — x\n") == frozenset()


STRUCK = f"- ~~{NAS} — {SAID}~~ superseded 2026-09-24"
HEAD = f"""# MEMORY

## Pinned
- The vet is Dr Marlowe — [own] {SAID}

## About you
- {NAS} — [own] {SAID}
- ~~Rent is 1900 — you, chat, 2026-09-01~~ superseded 2026-09-10
"""
DAY_NOTE = f"# {DAY}\n- {NAS} — {SAID}\n- {NAS} — {SAID}\n"
AREA = f"---\ntitle: Money\nas_of: {DAY}\n---\n## Claims\n- Rent is 2000 — {SAID}\n"
PERSON = f"# Dana\n- Dana is the vet's niece — {SAID}\n"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    write_note("MEMORY.md", HEAD)
    write_note(f"memory/{DAY}.md", DAY_NOTE)
    write_note("memory/areas/money.md", AREA)
    write_note("memory/people/dana.md", PERSON)
    index_mod.reindex(conn)
    yield conn
    conn.close()


def _rows(conn, path):
    return [tuple(r) for r in conn.execute(
        "SELECT claim_id, kind, area, pinned, state, line_no FROM claims WHERE path = ? "
        "ORDER BY line_no", (path,))]


def test_a_rebuild_fills_the_identity_columns_from_the_folder(mem):
    pinned, about, struck = claimid.claim_ids(
        "MEMORY.md", ["The vet is Dr Marlowe", NAS, "Rent is 1900"], [True, False, False])
    assert _rows(mem, "MEMORY.md") == [
        (pinned, "head", "", 1, "live", 4), (about, "head", "", 0, "live", 7),
        (struck, "head", "", 0, "superseded", 8)]
    assert _rows(mem, "memory/areas/money.md") == [
        (claimid.claim_id("memory/areas/money.md", "Rent is 2000", 0), "area", "money", 0,
         "live", 6)]
    assert [r[1] for r in _rows(mem, "memory/people/dana.md")] == ["person"]
    assert [r[1] for r in _rows(mem, f"memory/{DAY}.md")] == ["day", "day"]


def test_two_identical_lines_of_a_note_are_two_claims(mem):
    first, second = (r[0] for r in _rows(mem, f"memory/{DAY}.md"))
    assert first != second


def test_a_line_added_above_a_claim_moves_its_line_and_keeps_its_id(mem):
    before = {r[0]: r[5] for r in _rows(mem, f"memory/{DAY}.md")}
    write_note(f"memory/{DAY}.md", f"# {DAY}\n- Rent is due on the first — {SAID}\n"
               + DAY_NOTE.split("\n", 1)[1])
    index_mod.reindex(mem)
    after = {r[0]: r[5] for r in _rows(mem, f"memory/{DAY}.md")}
    assert set(before) < set(after) and all(after[i] == before[i] + 1 for i in before)


def test_striking_the_first_of_two_copies_leaves_both_ids_as_they_were(mem):
    before = [r[0] for r in _rows(mem, f"memory/{DAY}.md")]
    write_note(f"memory/{DAY}.md", f"# {DAY}\n{STRUCK}\n- {NAS} — {SAID}\n")
    index_mod.reindex(mem)
    after = _rows(mem, f"memory/{DAY}.md")
    assert [r[0] for r in after] == before
    assert [r[4] for r in after] == ["superseded", "live"]


def test_a_move_re_ids_the_claims_it_carries(mem):
    old = {r[0] for r in _rows(mem, "memory/people/dana.md")}
    folder.move(mem, "memory/people/dana.md", "memory/areas/dana.md", actor="owner:test",
                trace_id="t1")
    new = {r[0] for r in _rows(mem, "memory/areas/dana.md")}
    assert new and not new & old
    assert not _rows(mem, "memory/people/dana.md")


def test_an_edit_re_ids_the_claim_it_changes_and_no_other(mem):
    before = {r[0] for r in _rows(mem, "memory/areas/money.md")}
    write_note("memory/areas/money.md", AREA.replace("2000", "2100"))
    index_mod.reindex(mem)
    after = {r[0] for r in _rows(mem, "memory/areas/money.md")}
    assert after and not after & before
    assert len(_rows(mem, "MEMORY.md")) == 3
