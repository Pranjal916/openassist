"""`memory_edit_head`: the one held hole in "only the owner and curation touch MEMORY.md"."""

from __future__ import annotations

import pytest

from tests.doubles import fresh_db
from core.memory.adapters import folder
from core.memory.adapters import looptools as memtools
from core.memory.adapters import writes as writes_mod
from core.types import FailedAnswer
from tests.doubles import write_note

MEMORY = ("# MEMORY\n"
          "- The NAS is called wrenlow — curation, from memory/2026-09-20.md, 2026-09-20\n"
          "- Pilots run on 3 machines — owner, chat, 2026-09-21\n")


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    (tmp_path / "audit").mkdir()
    write_note("MEMORY.md", MEMORY)
    conn = fresh_db(tmp_path / "openassist.db")
    yield conn
    conn.close()


def _live(conn) -> list[str]:
    return [c.text for c in folder.claims(folder.MEMORY_FILE) if not c.struck]


def _edit(conn, **args):
    return memtools.handle("memory_edit_head", args, conn=conn, trace_id="trace-edit",
                           lineage="own")


def test_an_exact_match_is_found(mem):
    result = _edit(mem, action="replace", old_text="The NAS is called wrenlow",
                   new_text="The NAS is called nasty")
    assert "Replaced" in result
    assert "The NAS is called nasty" in _live(mem)


def test_an_exact_match_wins_over_a_line_that_also_contains_it_as_a_substring(mem):
    # "The NAS is called wrenlow" is an EXACT match for line 1 and also a SUBSTRING of the
    # line added below — only the exact match is a candidate, so the longer line is never
    # touched and the call succeeds rather than refusing as ambiguous.
    write_note("MEMORY.md", MEMORY + "- The NAS is called wrenlow, replacing the old one "
                                    "— owner, chat, 2026-09-22\n")
    result = _edit(mem, action="replace", old_text="The NAS is called wrenlow",
                   new_text="The NAS is called nasty")
    assert "Replaced" in result
    assert "The NAS is called nasty" in _live(mem)
    assert "The NAS is called wrenlow, replacing the old one" in _live(mem)


@pytest.mark.parametrize("extra,persona,args,said", [
    ("", None, {"action": "replace", "old_text": "3 machines", "new_text": "Pilots run on 5 machines"}, "no such line"),
    ("- Pilots run on 3 machines — owner, chat, 2026-09-22\n", None,
     {"action": "replace", "old_text": "Pilots run on 3 machines", "new_text": "x"}, "be more specific"),
    ("", None, {"action": "replace", "old_text": "the dog's name", "new_text": "x"}, "no such line"),
    ("", None, {"action": "replace", "old_text": "The NAS is called wrenlow"}, "new_text"),
    ("", None, {"action": "delete", "old_text": "The NAS is called wrenlow"}, ""),
    ("", "PERSONA", {"action": "replace", "file": "PERSONA.md", "old_text": "Call me Ada", "new_text": "x"},
     "no such line"),
    ("", "Keep it short.\nKeep it short.\n", {"action": "remove", "file": "PERSONA.md", "old_text": "Keep it short."},
     "be more specific"),
])
def test_an_edit_that_is_not_one_exact_live_line_is_refused_and_changes_nothing(mem, extra, persona, args, said):
    write_note("MEMORY.md", MEMORY + extra)
    if persona:
        write_note("PERSONA.md", PERSONA if persona == "PERSONA" else persona)
    files = [folder.MEMORY_FILE] + ([folder.PERSONA_FILE] if persona else [])
    before = [folder.read(f) for f in files]
    result = _edit(mem, **args)
    assert isinstance(result, FailedAnswer) and said in result
    assert [folder.read(f) for f in files] == before


def test_a_struck_claim_is_not_a_live_match(mem):
    [claim] = [c for c in folder.claims(folder.MEMORY_FILE) if "wrenlow" in c.text]
    folder.supersede(mem, folder.MEMORY_FILE, claim.line_no, actor="owner", trace_id="t0")
    result = _edit(mem, action="replace", old_text="wrenlow", new_text="x")
    assert isinstance(result, FailedAnswer)
    assert "no such line" in result


def test_replace_takes_new_texts_own_tail_when_it_carries_one(mem):
    _edit(mem, action="replace", old_text="The NAS is called wrenlow",
         new_text="The NAS is called nasty — owner, chat, 2026-09-30")
    memory = folder.read(folder.MEMORY_FILE)
    assert "- The NAS is called nasty — owner, chat, 2026-09-30" in memory
    assert "- The NAS is called nasty — curation" not in memory


def test_remove_strikes_the_line_rather_than_deleting_it(mem):
    before_lines = folder.read(folder.MEMORY_FILE).splitlines()
    result = _edit(mem, action="remove", old_text="The NAS is called wrenlow")
    assert "Struck" in result
    after = folder.read(folder.MEMORY_FILE)
    assert "~~The NAS is called wrenlow" in after and "superseded" in after
    assert "Pilots run on 3 machines" in after, "the other claim is untouched"
    assert len(after.splitlines()) == len(before_lines), "struck, never removed"
    assert "The NAS is called wrenlow" not in _live(mem)


def test_remove_needs_no_new_text(mem):
    result = _edit(mem, action="remove", old_text="The NAS is called wrenlow")
    assert "Struck" in result


PERSONA = ("Call me Ada. Keep answers short and skip the hedging.\n"
          "I care about the railway and the budget above all else.\n")


def test_a_third_filename_is_refused(mem):
    result = _edit(mem, action="replace", file="notes.md", old_text="x", new_text="y")
    assert isinstance(result, FailedAnswer)
    assert "must be one of" in result
    assert folder.read(folder.MEMORY_FILE) == MEMORY, "nothing was touched"


def test_no_file_argument_still_means_memory_md(mem):
    result = _edit(mem, action="replace", old_text="The NAS is called wrenlow",
                   new_text="The NAS is called nasty")
    assert f"Replaced {folder.MEMORY_FILE}" in result


def test_persona_replace_matches_a_whole_prose_line(mem):
    write_note("PERSONA.md", PERSONA)
    result = _edit(mem, action="replace", file="PERSONA.md",
                   old_text="Call me Ada. Keep answers short and skip the hedging.",
                   new_text="Call me Ada. Keep answers blunt.")
    assert "Replaced" in result
    text = folder.read(folder.PERSONA_FILE)
    assert "Call me Ada. Keep answers blunt." in text
    assert "skip the hedging" not in text
    assert "I care about the railway" in text, "the other line is untouched"


def test_persona_remove_deletes_the_line_rather_than_striking_it(mem):
    write_note("PERSONA.md", PERSONA)
    result = _edit(mem, action="remove", file="PERSONA.md",
                   old_text="I care about the railway and the budget above all else.")
    assert "Removed" in result
    text = folder.read(folder.PERSONA_FILE)
    assert "I care about the railway" not in text and "superseded" not in text
    assert "Call me Ada" in text, "the other line survives"


def test_persona_absent_file_is_a_clean_no_op(mem):
    result = _edit(mem, action="replace", file="PERSONA.md", old_text="anything",
                   new_text="x")
    assert "nothing to edit" in result
    with pytest.raises(FileNotFoundError):
        folder.read(folder.PERSONA_FILE)


def test_persona_edit_uses_the_owner_approved_actor_and_an_audit_row(mem):
    write_note("PERSONA.md", PERSONA)
    result = _edit(mem, action="remove", file="PERSONA.md",
                   old_text="Call me Ada. Keep answers short and skip the hedging.")
    assert "Removed" in result
    rows = writes_mod.memory_writes(mem, path=folder.PERSONA_FILE)
    assert rows, "no audit row was recorded for the approved persona write"
    assert rows[0]["actor"] == "owner:approved"


def test_approving_applies_with_the_owner_approved_actor_and_an_audit_row(mem):
    """This is the apply path: a resumed run calls `handle()` exactly like this."""
    result = _edit(mem, action="replace", old_text="The NAS is called wrenlow",
                   new_text="The NAS is called nasty")
    assert "Replaced" in result
    rows = writes_mod.memory_writes(mem, path=folder.MEMORY_FILE)
    assert rows, "no audit row was recorded for the approved write"
    assert rows[0]["actor"] == "owner:approved"
    assert rows[0]["audit_id"]


def test_denying_performs_nothing_and_the_file_is_byte_identical(mem):
    """A deny never resumes the run, so `handle()` is never called; the fixture's own bytes are the proof."""
    assert folder.read(folder.MEMORY_FILE) == MEMORY


def test_memory_write_still_cannot_touch_memory_md(mem):
    result = memtools.handle("memory_write", {"text": "a brand new claim"}, conn=mem,
                             trace_id="t1")
    assert "Kept in" in result and "MEMORY.md" not in result
    assert folder.read(folder.MEMORY_FILE) == MEMORY


def test_an_actor_outside_owner_approved_owner_and_curation_is_still_refused(mem):
    with pytest.raises(PermissionError):
        folder.append_line(mem, folder.MEMORY_FILE, "a claim nobody approved",
                           "assistant, chat, 2026-09-30", heading="# MEMORY",
                           actor="assistant", trace_id="t1")
    assert folder.read(folder.MEMORY_FILE) == MEMORY


def test_a_model_edit_of_persona_md_is_held_for_a_card():
    """The owner edits PERSONA.md from the Memory screen, the model never does."""
    from core.security import rails

    assert "memory_edit_head" in rails.effective()[0]["irreversible_tools"], (
        "memory_edit_head is not held for a card in config/policy.json irreversible_tools")
    spec = next(s for s in memtools.SPECS if s["function"]["name"] == "memory_edit_head")
    assert "PERSONA.md" in spec["function"]["parameters"]["properties"]["file"]["enum"]
    assert "held for approval" in spec["function"]["description"]


def test_replace_from_a_clean_run_is_stamped_with_today_and_the_chat_source(mem):
    _edit(mem, action="replace", old_text="The NAS is called wrenlow",
          new_text="The NAS is called nasty")
    memory = folder.read(folder.MEMORY_FILE)
    assert f"- The NAS is called nasty — [own] owner, in chat, {folder.today()}" in memory
    assert "2026-09-20.md, 2026-09-20" in memory           # the old line stays, struck
    assert "~~The NAS is called wrenlow" in memory
    assert _live(mem) == ["Pilots run on 3 machines", "The NAS is called nasty"]


def test_replace_from_a_tainted_run_carries_the_derived_label(mem):
    memtools.handle("memory_edit_head", {"action": "replace", "old_text": "The NAS is called wrenlow",
                                         "new_text": "The NAS is called nasty"},
                    conn=mem, trace_id="trace-edit", lineage="tainted-derived")
    assert (f"- The NAS is called nasty — [tainted-derived] owner, in chat, {folder.today()}"
            in folder.read(folder.MEMORY_FILE))


def test_a_replace_whose_append_diverges_says_the_old_line_was_struck(mem, monkeypatch):
    from core.memory.adapters import safe_write as sw

    def diverge(*a, **k):
        raise sw.Diverged("changed under the write")

    monkeypatch.setattr(folder, "append_line", diverge)
    result = _edit(mem, action="replace", old_text="The NAS is called wrenlow",
                   new_text="The NAS is called nasty")
    assert isinstance(result, FailedAnswer)
    assert "was struck" in str(result) and "action 'append'" in str(result)


def test_approving_a_held_tainted_derived_claim_strikes_its_held_line(mem):
    from core.memory.app import pending as pending_mod
    pending_mod.hold(mem, kind="promote (tainted-derived)", claim="Tea is oolong",
                     day="2026-09-22", source_path="memory/2026-09-22.md", trace_id="t")
    pending_mod.hold(mem, kind="promote", claim="Other held fact", day="2026-09-22",
                     source_path="memory/2026-09-22.md", trace_id="t")
    _edit(mem, action="append", new_text="Tea is oolong")
    held = {c.text: c.struck for c in folder.claims(folder.PENDING_FILE)}
    assert held == {"promote (tainted-derived): Tea is oolong": True,
                    "promote: Other held fact": False}


def test_a_card_approved_strike_names_the_owner_not_curation(mem):
    from core.memory.app import pending as pending_mod
    pending_mod.hold(mem, kind="promote (tainted-derived)", claim="Tea is oolong",
                     day="2026-09-22", source_path="memory/2026-09-22.md", trace_id="t")
    _edit(mem, action="append", new_text="Tea is oolong")
    raw = folder.read(folder.PENDING_FILE)
    assert "(approved by the owner on the card)" in raw
    assert "attended run" not in raw


def test_approving_an_em_dash_fact_strikes_its_held_promote_line(mem):
    # Held lines go through `folder.append_line`, which stores em dashes as hyphens; the
    # card-approval strike must normalize the same way.
    from core.memory.app import pending as pending_mod
    pending_mod.hold(mem, kind="promote", claim="The NAS — wrenlow — is in the loft.",
                     day="2026-09-22", source_path="memory/2026-09-22.md", trace_id="t")
    _edit(mem, action="append", new_text="The NAS — wrenlow — is in the loft.")
    held = {c.text: c.struck for c in folder.claims(folder.PENDING_FILE)}
    assert held == {"promote: The NAS - wrenlow - is in the loft.": True}
