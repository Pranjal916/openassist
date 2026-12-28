"""The owner's verbs on one claim, held to their own rules."""

from __future__ import annotations

import pytest

from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory.adapters import safe_write as sw
from core.memory.adapters.claimrows import FolderNotes
from core.memory import claimverbs
from core.memory.app import claim_actions as actions
from core.memory.domain import claimedit, claimid
from tests.doubles import fresh_db, set_cap, write_note

DAY = "2026-09-23"
SAID = f"you, chat, {DAY}"
LINE = f"- The NAS is called wrenlow — {SAID}"


def test_a_strike_reads_back_as_the_folder_reads_a_struck_line_and_a_new_line_stands_under_it():
    text = f"# {DAY}\n{LINE}\n- Rent is due — {SAID}\n"
    out = claimedit.strike(text, 2, "2026-09-24", "edited by the owner", "- The NAS is wrenlow — x")
    found = folder.claims("memory/x.md", out)
    assert [(c.line_no, c.text, c.struck, c.struck_on) for c in found] == [
        (2, "The NAS is called wrenlow", True, "2026-09-24"), (3, "The NAS is wrenlow", False, None),
        (4, "Rent is due", False, None)]
    assert found[0].source == SAID


def test_a_claim_line_folds_whitespace_and_the_em_dash_and_refuses_nothing():
    assert claimedit.claim_line("  a — b\n c ", "x, 2026-09-01") == "- a - b c — x, 2026-09-01"
    with pytest.raises(ValueError):
        claimedit.claim_line(" \n ", "x")


@pytest.mark.parametrize("head,expected", [
    ("# MEMORY\n\n## Pinned\n- a — x\n\n## Other\n- b — x\n",
     "# MEMORY\n\n## Pinned\n- a — x\n- PIN\n\n## Other\n- b — x\n"),
    ("# MEMORY\n## pinned\n\n## Other\n", "# MEMORY\n## pinned\n- PIN\n\n## Other\n"),
    ("# MEMORY\n\n## Pinned\n- a — x\n", "# MEMORY\n\n## Pinned\n- a — x\n- PIN\n"),
    ("# MEMORY\n- b — x\n", "# MEMORY\n\n## Pinned\n- PIN\n\n## About you\n- b — x\n"),
    ("# MEMORY\n\n## Facts\n- b — x\n", "# MEMORY\n\n## Pinned\n- PIN\n\n## Facts\n- b — x\n"),
    ("# MEMORY\n## Facts\n", "# MEMORY\n\n## Pinned\n- PIN\n\n## Facts\n"),
    ("# MEMORY\n", "# MEMORY\n\n## Pinned\n- PIN\n\n## About you\n"),
    ("", "## Pinned\n- PIN\n\n## About you\n"),
    ("- b — x\n", "## Pinned\n- PIN\n\n## About you\n- b — x\n"),
])
def test_a_pin_goes_last_under_the_pinned_heading_or_opens_that_section(head, expected):
    out, line_no = claimedit.pinned(head, "- PIN")
    assert out == expected
    assert out.split("\n")[line_no - 1] == "- PIN" and line_no in claimid.pinned_lines(out)


def test_a_pin_standing_word_for_word_comes_back_as_it_is_and_one_below_the_section_does_not_count():
    head = "# MEMORY\n\n## Pinned\n- PIN\n\n## About you\n- PIN2\n"
    assert claimedit.pinned(head, "- PIN") == (head, 4)
    assert claimedit.pinned(head, "- PIN2")[0].split("\n")[3:5] == ["- PIN", "- PIN2"]


def test_a_pin_saying_the_same_words_on_another_day_or_from_another_note_is_the_pin_and_not_a_second_one():
    """"parity: sign emails with a first name…" stood pinned three times, written on three days."""
    head = "# MEMORY\n\n## Pinned\n- Sign emails with a first name — [own] you, memory page, 2026-11-06\n"
    again = claimedit.claim_line("Sign  emails with a first name", claimedit.owner_source("2026-11-10"))
    assert claimedit.pinned(head, again) == (head, 4)
    pin = claimedit.claim_line("Sign emails with a first name", claimedit.pin_source("mail, 2026-11-07", "abc"))
    assert claimedit.pinned(head, pin) == (head, 4)
    other = claimedit.claim_line("Sign emails with a full name", claimedit.owner_source("2026-11-10"))
    assert claimedit.pinned(head, other)[0] != head


def test_pinning_a_claim_whose_words_are_already_pinned_writes_nothing(mem):
    notes = Spy(mem)
    first = actions.PinClaim(notes)(_id(mem, "The NAS is called wrenlow"), trace_id="t1")
    assert notes.written == ["MEMORY.md"] and first.trace_id == "t1"
    write_note(f"memory/{DAY}.md", f"# {DAY}\n- Ran 5 km — {SAID}\n- The NAS is called wrenlow — you, chat, 2026-09-24\n")
    index_mod.reindex(mem)
    day_copy = mem.execute("SELECT claim_id FROM claims WHERE text = ? AND path LIKE 'memory/%'",
                           ("The NAS is called wrenlow",)).fetchone()[0]
    again = actions.PinClaim(notes)(day_copy, trace_id="t2")
    assert notes.written == ["MEMORY.md"], "the same words were pinned a second time"
    assert again.trace_id is None and again.claim.id == first.claim.id


def test_the_source_of_a_claim_the_owner_typed_is_own_and_ends_in_the_day():
    assert claimedit.owner_source(DAY) == f"[own] you, memory page, {DAY}"
    [found] = folder.claims("MEMORY.md", claimedit.claim_line("Tea is green", claimedit.owner_source(DAY)))
    assert found.lineage == "own" and found.source.endswith(DAY)


def test_a_claim_appended_after_a_made_pinned_section_is_not_pinned():
    out, line_no = claimedit.pinned("# MEMORY\n", "- PIN — x")
    assert line_no in claimid.pinned_lines(out)
    later, line_no = claimedit.appended(out, "- later — x", "# MEMORY")
    assert line_no not in claimid.pinned_lines(later)


def test_an_append_is_the_folders_own_and_a_line_already_there_is_not_added_twice():
    out, line_no = claimedit.appended("", "- a — x", "# Dana")
    assert (out, line_no) == ("# Dana\n- a — x\n", 2)
    assert claimedit.appended(out, "- a — x", "# Dana") == (out, 2)
    more, at = claimedit.appended(out, "- b — x", "# Dana")
    assert (more, at) == ("# Dana\n- a — x\n- b — x\n", 3)


def test_the_pin_marker_follows_the_label_and_leaves_the_day_last():
    pin = claimedit.pin_source("[outside] mail, 2026-09-01", "abc")
    assert pin == "[outside] pin of abc, mail, 2026-09-01"
    assert claimedit.pin_source("mail, 2026-09-01", "abc") == "pin of abc, mail, 2026-09-01"


class Spy(FolderNotes):
    """The real folder and index, recording each write; `fail_on` makes the write to that path fail."""

    def __init__(self, conn, fail_on: str = "") -> None:
        super().__init__(conn)
        self.written: list[str] = []
        self.fail_on = fail_on

    def write(self, path, text, *, expect, trace_id):
        if path == self.fail_on:
            raise actions.Changed(expect, "moved")
        self.written.append(path)
        super().write(path, text, expect=expect, trace_id=trace_id)


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    write_note("MEMORY.md", f"# MEMORY\n\n## Pinned\n\n## About you\n{LINE}\n")
    write_note(f"memory/{DAY}.md", f"# {DAY}\n- Ran 5 km — {SAID}\n")
    index_mod.reindex(conn)
    yield conn
    conn.close()


def _id(conn, text):
    return conn.execute("SELECT claim_id FROM claims WHERE text = ?", (text,)).fetchone()[0]


def _sha(path):
    return sw.read_for_write(path)[0]


def test_an_edit_against_a_stale_digest_is_refused_before_anything_is_written(mem):
    notes = Spy(mem)
    with pytest.raises(actions.Changed) as stale:
        actions.EditClaim(notes)(_id(mem, "Ran 5 km"), "Ran 6 km", "0" * 64, trace_id="t")
    assert (stale.value.expected, notes.written) == ("0" * 64, [])


def test_a_pin_the_head_has_no_room_for_is_refused_before_anything_is_written(mem, monkeypatch):
    set_cap(monkeypatch, "memory_md_bytes", 10)
    notes = Spy(mem)
    with pytest.raises(actions.NoRoom):
        actions.PinClaim(notes)(_id(mem, "Ran 5 km"), trace_id="t")
    assert notes.written == []


def test_a_move_writes_the_target_first_so_a_failed_strike_leaves_the_claim_in_both_places(mem):
    ran = _id(mem, "Ran 5 km")
    notes = Spy(mem, fail_on=f"memory/{DAY}.md")
    with pytest.raises(actions.Changed):
        actions.MoveClaim(notes)(ran, area="health", trace_id="t")
    assert notes.written == ["memory/areas/health.md"]
    assert [c.struck for c in folder.claims(f"memory/{DAY}.md")] == [False]
    assert [c.text for c in folder.claims("memory/areas/health.md")] == ["Ran 5 km"]


def test_running_a_half_done_move_again_finishes_it_without_a_second_copy(mem):
    ran = _id(mem, "Ran 5 km")
    with pytest.raises(actions.Changed):
        actions.MoveClaim(Spy(mem, fail_on=f"memory/{DAY}.md"))(ran, area="health", trace_id="t")
    done = actions.MoveClaim(Spy(mem))(ran, area="health", trace_id="t2").claim
    assert (done.path, done.state) == ("memory/areas/health.md", "live")
    assert [c.text for c in folder.claims("memory/areas/health.md")] == ["Ran 5 km"]
    assert [c.struck for c in folder.claims(f"memory/{DAY}.md")] == [True]


def test_a_verb_that_writes_nothing_answers_no_trace_and_one_that_writes_answers_its_own(mem):
    ran, notes = _id(mem, "Ran 5 km"), Spy(mem)
    same = actions.EditClaim(notes)(ran, " Ran  5 km ", _sha(f"memory/{DAY}.md"), trace_id="t")
    again = actions.MoveClaim(notes)(ran, area="health", trace_id="t")
    stay = actions.MoveClaim(notes)(again.claim.id, area="health", trace_id="t")
    assert [a.trace_id for a in (same, again, stay)] == [None, "t", None]
    assert notes.written == ["memory/areas/health.md", f"memory/{DAY}.md"]


def test_an_unpin_of_a_live_claim_that_is_no_pin_is_not_a_gone_claim_and_writes_nothing(mem):
    notes = Spy(mem)
    with pytest.raises(claimverbs.NotPinned):
        actions.UnpinClaim(notes)(_id(mem, "The NAS is called wrenlow"), trace_id="t")
    with pytest.raises(claimverbs.ClaimGone):
        actions.UnpinClaim(notes)("0" * 16, trace_id="t")
    assert notes.written == []


def test_an_edit_that_would_overfill_the_head_is_refused_and_one_that_shortens_it_is_not(mem, monkeypatch):
    nas, notes = _id(mem, "The NAS is called wrenlow"), Spy(mem)
    sha = _sha("MEMORY.md")
    set_cap(monkeypatch, "memory_md_bytes", len(folder.read("MEMORY.md").encode()))
    with pytest.raises(actions.NoRoom):
        actions.EditClaim(notes)(nas, "The NAS is called wrenlow, and it is in the hall", sha, trace_id="t")
    assert notes.written == []
    set_cap(monkeypatch, "memory_md_bytes", 10)
    shorter = actions.EditClaim(notes)(nas, "The NAS is wrenlow", sha, trace_id="t")
    assert (shorter.claim.text, notes.written) == ("The NAS is wrenlow", ["MEMORY.md"])


def test_a_write_whose_index_pass_failed_is_never_answered_with_the_row_the_index_holds(mem, monkeypatch):
    ran = _id(mem, "Ran 5 km")

    def broken(*_args, **_kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(index_mod, "upsert", broken)
    with pytest.raises(claimverbs.IndexBehind):
        actions.EditClaim(Spy(mem))(ran, "Ran 6 km", _sha(f"memory/{DAY}.md"), trace_id="t")
    assert [c.text for c in folder.claims(f"memory/{DAY}.md")] == ["Ran 5 km", "Ran 6 km"]


def test_a_created_claim_answers_its_trace_only_when_it_wrote(mem):
    notes = Spy(mem)
    first = actions.CreateClaim(notes)("Tea is green", area="health", trace_id="t1")
    again = actions.CreateClaim(notes)(" Tea is   green ", area="health", trace_id="t2")
    assert (first.trace_id, again.trace_id, again.claim.id) == ("t1", None, first.claim.id)
    assert notes.written == ["memory/areas/health.md"]


def test_a_created_claim_that_is_too_long_or_a_secret_is_refused_before_any_note_is_read(mem):
    notes = Spy(mem)
    with pytest.raises(ValueError):
        actions.CreateClaim(notes)("a" * 601, head=True, trace_id="t")
    with pytest.raises(folder.SensitiveClaim):
        actions.CreateClaim(notes)("The wifi password is hunter2", head=True, trace_id="t")
    assert notes.written == []


def test_an_edit_that_is_too_long_or_a_secret_is_refused_as_a_create_is_and_writes_nothing(mem):
    """An edit is the same door as a create into a note whose head goes to the provider on every turn."""
    notes = Spy(mem)
    ran, sha = _id(mem, "Ran 5 km"), _sha(f"memory/{DAY}.md")
    with pytest.raises(ValueError):
        actions.EditClaim(notes)(ran, "a" * 601, sha, trace_id="t")
    with pytest.raises(folder.SensitiveClaim):
        actions.EditClaim(notes)(ran, "The wifi password is hunter2", sha, trace_id="t")
    assert notes.written == []
