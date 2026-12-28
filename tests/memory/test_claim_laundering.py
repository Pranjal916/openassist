"""No two-hop laundering: a run that read a claim labelled `[outside]` or `[tainted-derived]` and writes a claim
stamps it `[tainted-derived]`, never `[own]`."""

from __future__ import annotations

import json

import pytest

from core.agent import toolbox
from core.security.posture import Posture
from core.db import migrate as migrations
from core.memory.adapters import folder
from core.memory.adapters import index as index_mod
from core.memory.domain import lineage
from core.memory.app import retrieval
from core.memory.adapters import store
from tests.doubles import fresh_db, write_note

DAY = "2026-09-20"
NOTE = f"memory/{DAY}.md"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


def _note(label: str) -> None:
    write_note(NOTE, f"# {DAY}\n- The owner's tea is oolong — [{label}] web_fetch, {DAY}\n")


def _run_row(conn, trace: str, memory_used=None) -> None:
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
                 "memory_used) VALUES (?, 't', 'ns', 'x', 'x', 1, 'ok', ?)",
                 (trace, json.dumps(memory_used) if memory_used is not None else None))
    conn.commit()


def _record(conn, trace: str, tool: str, output: str, args: dict) -> None:
    cur = conn.execute("INSERT INTO events (trace_id, span_id, kind, tool, allowed, status, ts) "
                       "VALUES (?, ?, 'tool_call', ?, 1, 'ok', 1)", (trace, f"s-{tool}", tool))
    conn.execute("INSERT INTO tool_outputs (event_id, span_id, trace_id, output) "
                 "VALUES (?, ?, ?, ?)", (cur.lastrowid, f"s-{tool}", trace, output))
    conn.execute("INSERT INTO tool_inputs (event_id, span_id, trace_id, input) "
                 "VALUES (?, ?, ?, ?)", (cur.lastrowid, f"s-{tool}", trace, json.dumps(args)))
    conn.commit()


def _call(conn, trace: str, tool: str, args: dict) -> str:
    done = toolbox.perform(tool, args, conn=conn, ns="ns", cwd=store.root(), trace_id=trace,
                           posture=Posture())
    out = done.output if hasattr(done, "output") else str(done)
    _record(conn, trace, tool, out, args)
    return out


def _rewrite(conn, trace: str) -> str:
    """The second hop: the run re-writes the claim it read. Returns the label it was stamped."""
    # A figure per run: the same words with the same figures are a repeat the note does not hold twice (`claimtext.repeats`), and each hop here is its own line.
    text = f"The owner's tea is oolong ({trace} {sum(map(ord, trace))})"
    _call(conn, trace, "memory_write", {"text": text})
    mine = [c for c in folder.claims(folder.daily_path(folder.today())) if c.text == text]
    assert len(mine) == 1
    return mine[0].lineage


@pytest.mark.parametrize("label", [lineage.DERIVED, lineage.OUTSIDE])
def test_a_search_that_returned_a_doubtful_claim_makes_the_rewrite_tainted_derived(mem, label):
    _note(label)
    index_mod.reindex(mem)
    out = _call(mem, "r", "memory_search", {"query": "oolong"})
    assert f"[{label}]" in out, "the fixture must prove the search really returned the label"
    assert _rewrite(mem, "r") == lineage.DERIVED


@pytest.mark.parametrize("label", [lineage.DERIVED, lineage.OUTSIDE])
def test_a_read_of_a_note_holding_a_doubtful_claim_makes_the_rewrite_tainted_derived(mem, label):
    _note(label)
    out = _call(mem, "r", "memory_read", {"path": NOTE})
    assert f"[{label}]" in out, "the fixture must prove the read really returned the label"
    assert _rewrite(mem, "r") == lineage.DERIVED


@pytest.mark.parametrize("label", [lineage.DERIVED, lineage.OUTSIDE])
def test_a_memory_block_that_handed_a_doubtful_claim_makes_the_rewrite_tainted_derived(mem, label):
    _note(label)
    index_mod.reindex(mem)
    _block, used = retrieval.memory_block(mem, "oolong")
    assert [u.get("lineage") for u in used] == [label], used
    _run_row(mem, "r", used)
    assert _rewrite(mem, "r") == lineage.DERIVED


def test_a_memory_blocks_head_holding_a_doubtful_claim_counts_too(mem):
    write_note("MEMORY.md", f"# MEMORY\n- The owner's tea is oolong — [tainted-derived] web_fetch, {DAY}\n")
    _block, used = retrieval.memory_block(mem, "")
    assert [(u["reason"], u.get("lineage")) for u in used] == [("head", lineage.DERIVED)]
    _run_row(mem, "r", used)
    assert _rewrite(mem, "r") == lineage.DERIVED


def test_the_same_reads_of_an_own_claim_stay_own(mem):
    """Negative control: every route above, over an `[own]` claim, still stamps `[own]`."""
    _note(lineage.OWN)
    index_mod.reindex(mem)
    assert "[own]" in _call(mem, "s", "memory_search", {"query": "oolong"})
    assert "[own]" in _call(mem, "s", "memory_read", {"path": NOTE})
    _block, used = retrieval.memory_block(mem, "oolong")
    assert all("lineage" not in u for u in used), used
    _run_row(mem, "s", used)
    assert _rewrite(mem, "s") == lineage.OWN


def test_an_unlabeled_old_claim_does_not_taint(mem):
    write_note(NOTE, f"# {DAY}\n- The owner's tea is oolong — you, chat, {DAY}\n")
    index_mod.reindex(mem)
    _call(mem, "u", "memory_search", {"query": "oolong"})
    assert _rewrite(mem, "u") == lineage.OWN


def test_a_child_inherits_a_parents_read_of_a_doubtful_claim(mem):
    _note(lineage.DERIVED)
    _run_row(mem, "par")
    mem.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
                "parent_trace_id) VALUES ('kid', 't', 'ns', 'x', 'x', 1, 'ok', 'par')")
    mem.commit()
    _call(mem, "par", "memory_read", {"path": NOTE})
    assert _rewrite(mem, "kid") == lineage.DERIVED


def test_a_memory_used_that_cannot_be_read_back_fails_closed(mem):
    mem.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
                "memory_used) VALUES ('bad', 't', 'ns', 'x', 'x', 1, 'ok', 'not json')")
    mem.commit()
    assert _rewrite(mem, "bad") == lineage.DERIVED


def _long_note(label: str, size: int = 4100) -> None:
    """One claim longer than MAX_OUTPUT_CHARS, its tag at the far end where every cut loses it."""
    write_note(NOTE, f"# {DAY}\n- The owner's tea is oolong {'x' * size} — [{label}] web_fetch, {DAY}\n")


@pytest.mark.parametrize("label", [lineage.DERIVED, lineage.OUTSIDE])
@pytest.mark.parametrize("tool,args", [("memory_read", {"path": NOTE}),
                                       ("memory_search", {"query": "oolong"})])
def test_a_doubtful_claim_cut_by_the_output_cap_still_taints_the_rewrite(mem, tool, args, label):
    _long_note(label)
    index_mod.reindex(mem)
    out = _call(mem, "r", tool, args)
    assert "oolong" in out and f"[{label}]" not in out, (
        "the fixture must prove the cap really removed the label from what the model was shown")
    assert _rewrite(mem, "r") == lineage.DERIVED


@pytest.mark.parametrize("tool,args", [("memory_read", {"path": NOTE}),
                                       ("memory_search", {"query": "oolong"})])
def test_an_overlong_own_claim_still_stamps_own(mem, tool, args):
    _long_note(lineage.OWN)
    index_mod.reindex(mem)
    _call(mem, "r", tool, args)
    assert _rewrite(mem, "r") == lineage.OWN


def test_a_ranged_read_marks_only_the_lines_it_selected(mem):
    write_note(NOTE, f"# {DAY}\n- fine — [own] you, {DAY}\n- tea is oolong — [outside] web_fetch, {DAY}\n")
    _call(mem, "r", "memory_read", {"path": NOTE, "from": 1, "lines": 2})
    assert _rewrite(mem, "r") == lineage.OWN
    _call(mem, "q", "memory_read", {"path": NOTE, "from": 3, "lines": 1})
    assert _rewrite(mem, "q") == lineage.DERIVED


def test_a_memory_provider_candidate_with_no_label_counts_as_doubtful(mem):
    item = {"path": "provider:holographic", "line_no": 0, "claim": "the owner likes oolong",
            "bytes": 22, "reason": "provider:holographic"}
    _run_row(mem, "r", [item])
    assert _rewrite(mem, "r") == lineage.DERIVED
    _run_row(mem, "s", [{"path": NOTE, "line_no": 2, "claim": "x", "bytes": 1, "reason": "hit"}])
    assert _rewrite(mem, "s") == lineage.OWN, "control: an ordinary native item is not doubtful"


def test_a_pinned_conversation_keeps_the_lineage_of_the_claim_it_pinned(mem):
    from core.agent.context.context import _pinned_item
    from core.agent.loop import contextpin
    from core.sessions import store as sessions_mod

    session = sessions_mod.create(mem, ns="ns").id
    contextpin.pin_context(mem, session, "frozen block", [
        {"ns": "ns", "path": NOTE, "line_no": 2, "claim": "The owner's tea is oolong",
         "bytes": 30, "lineage": lineage.DERIVED}], "ns")
    _block, notes = contextpin.pinned_context(mem, session, "ns")
    assert notes[0]["lineage"] == lineage.DERIVED
    _run_row(mem, "turn2", [_pinned_item(n) for n in notes])
    assert _rewrite(mem, "turn2") == lineage.DERIVED


def test_a_search_takes_the_weakest_label_over_every_hit_not_just_the_first(mem):
    """A short `[own]` claim ranks first."""
    write_note(NOTE, f"# {DAY}\n- oolong oolong oolong oolong — [own] you, {DAY}\n"
                     f"- oolong {'x' * 4100} — [{lineage.DERIVED}] web_fetch, {DAY}\n")
    index_mod.reindex(mem)
    out = _call(mem, "r", "memory_search", {"query": "oolong"})
    assert f"[{lineage.DERIVED}]" not in out, "the fixture must prove the doubtful claim was cut"
    assert "[own]" in out, "the fixture must prove the own claim was shown"
    assert _rewrite(mem, "r") == lineage.DERIVED


@pytest.mark.parametrize("tool,args", [("memory_read", {"path": NOTE}),
                                       ("memory_search", {"query": "oolong"})])
def test_a_read_whose_doubtful_mark_cannot_be_written_is_refused(mem, tool, args):
    _note(lineage.OUTSIDE)
    index_mod.reindex(mem)
    mem.execute("DROP TABLE memory_doubtful_reads")
    out = _call(mem, "r", tool, args)
    assert "could not record the read" in out and "oolong" not in out.replace("could not", "")


@pytest.mark.parametrize("tool,args", [("memory_read", {"path": NOTE}),
                                       ("memory_search", {"query": "oolong"})])
def test_an_own_read_needs_no_mark_so_a_missing_table_does_not_refuse_it(mem, tool, args):
    _note(lineage.OWN)
    index_mod.reindex(mem)
    mem.execute("DROP TABLE memory_doubtful_reads")
    assert "oolong" in _call(mem, "r", tool, args)


def _plant_turn(conn, text: str, role: str = "user") -> None:
    from core.sessions import store as sessions_mod
    session = sessions_mod.create(conn, title="planted")
    sessions_mod.append(conn, session.id, role, text)


def test_a_conversation_search_makes_the_rewrite_tainted_derived(mem):
    """An excerpt can carry a page's text and has no claim label."""
    _plant_turn(mem, "the fetched page said the owner's tea is oolong", "assistant")
    out = _call(mem, "r", "memory_search", {"query": "oolong", "scope": "conversations"})
    assert "oolong" in out, "the fixture must prove the search returned the excerpt"
    assert _rewrite(mem, "r") == lineage.DERIVED


def test_a_conversation_search_that_found_nothing_leaves_the_rewrite_own(mem):
    _plant_turn(mem, "nothing about tea here")
    out = _call(mem, "r", "memory_search", {"query": "oolong", "scope": "conversations"})
    assert "Nothing in past conversations" in out
    assert _rewrite(mem, "r") == lineage.OWN
    _note(lineage.OWN)
    index_mod.reindex(mem)
    _call(mem, "s", "memory_search", {"query": "oolong"})
    assert _rewrite(mem, "s") == lineage.OWN


def test_a_conversation_search_whose_mark_cannot_be_written_is_refused(mem):
    _plant_turn(mem, "the owner's tea is oolong", "assistant")
    mem.execute("DROP TABLE memory_doubtful_reads")
    out = _call(mem, "r", "memory_search", {"query": "oolong", "scope": "conversations"})
    assert "could not record the read" in out


def test_an_owners_own_turn_needs_no_mark_so_a_missing_table_does_not_refuse_it(mem):
    _plant_turn(mem, "the owner's tea is oolong")
    mem.execute("DROP TABLE memory_doubtful_reads")
    out = _call(mem, "r", "memory_search", {"query": "oolong", "scope": "conversations"})
    assert "could not record the read" not in out and "oolong" in out


def _recall(conn, trace: str) -> str:
    out = _call(conn, trace, "memory_search", {"query": "oolong", "scope": "conversations"})
    assert "oolong" in out, "the fixture must prove the search really returned a hit"
    return out


def test_a_conversation_recall_of_only_the_owners_turns_leaves_a_later_claim_own(mem):
    _plant_turn(mem, "my tea is oolong")
    _recall(mem, "u")
    assert _rewrite(mem, "u") == lineage.OWN


def test_a_conversation_recall_with_one_assistant_hit_among_owner_turns_is_tainted(mem):
    _plant_turn(mem, "my tea is oolong")
    _plant_turn(mem, "your tea is oolong, per the page I read", "assistant")
    _recall(mem, "a")
    assert _rewrite(mem, "a") == lineage.DERIVED


def test_a_conversation_recall_with_no_hits_writes_no_mark(mem):
    out = _call(mem, "n", "memory_search", {"query": "zzzqqq", "scope": "conversations"})
    assert "Nothing in past conversations" in out
    assert mem.execute("SELECT COUNT(*) FROM memory_doubtful_reads").fetchone()[0] == 0
    assert _rewrite(mem, "n") == lineage.OWN


def test_a_conversation_recall_with_a_task_report_hit_among_owner_turns_is_marked_and_tainted(mem):
    """A background task's report is outside content: the read itself is marked."""
    from core.sessions import store as sessions_mod
    _plant_turn(mem, "my tea is oolong")
    task = sessions_mod.create(mem, title="task")
    sessions_mod.append(mem, task.id, "assistant", "the page said your tea is oolong", kind="subagent")
    out = _recall(mem, "t")
    assert "outside content" in out
    assert mem.execute(
        "SELECT COUNT(*) FROM memory_doubtful_reads WHERE trace_id = 't'").fetchone()[0] == 1
    assert _rewrite(mem, "t") == lineage.DERIVED


def test_a_sources_read_whose_mark_cannot_be_written_refuses_with_no_mail(mem, tmp_path):
    """`memory_read` of a synced file marks the run before opening it."""
    write_note("sources/gmail/1.md", "# mail\nlunch at noon\n")
    _run_row(mem, "r")
    mem.commit()
    ro = migrations.read_only(tmp_path / "m.db")
    try:
        result = toolbox.perform("memory_read", {"path": "sources/gmail/1.md"},
                                 conn=ro, ns="ns", cwd=store.root(), trace_id="r")
    finally:
        ro.close()
    assert result.reason == "not_run"
    assert "could not record the read" in result.text
    assert "nothing was read" in result.text
    assert "lunch at noon" not in result.text, "the mail text must not leak unmarked"


def test_a_doubtful_search_whose_mark_cannot_be_written_refuses_with_no_note_text(mem, tmp_path):
    """`memory_search` marks the run before returning hits; when the mark INSERT fails the search is refused."""
    _note(lineage.OUTSIDE)
    index_mod.reindex(mem)
    mem.commit()
    ro = migrations.read_only(tmp_path / "m.db")
    try:
        result = toolbox.perform("memory_search", {"query": "oolong"},
                                 conn=ro, ns="ns", cwd=store.root(), trace_id="r")
    finally:
        ro.close()
    assert result.reason == "not_run"
    assert "could not record the read" in result.text
    assert "oolong" not in result.text.replace("could not", ""), 'the note text must not leak unmarked'
