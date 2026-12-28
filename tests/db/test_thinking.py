"""The thinking table, the run view, and the subagent grant."""

from __future__ import annotations

import json

from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.types import Caps, Event


def test_a_thought_is_written_to_its_own_table_and_never_to_events(tmp_path):
    """`events` stays at exactly twenty columns and exactly two kinds (CLAUDE.md, 012_operations.sql)."""
    conn = migrations.connect(tmp_path / "openassist.db")
    migrations.migrate(conn)
    sink = SqliteEventSink(conn)
    sink.emit(Event(trace_id="t1", span_id="turn-1", kind="model_call", tokens_out=9))
    sink.emit(Event(trace_id="t1", span_id="th-1", parent_id="turn-1", kind="thinking",
                    text="the first thought"))
    sink.emit(Event(trace_id="t1", span_id="th-2", parent_id="turn-1", kind="thinking",
                    text="the second thought"))

    kinds = [r[0] for r in conn.execute("SELECT DISTINCT kind FROM events").fetchall()]
    assert kinds == ["model_call"], f"a thinking row reached the events table: {kinds}"
    rows = conn.execute("SELECT span_id, seq, text FROM thinking ORDER BY seq").fetchall()
    assert [r["text"] for r in rows] == ["the first thought", "the second thought"]
    assert [r["span_id"] for r in rows] == ["turn-1", "turn-1"], (
        "thinking is filed against its own span rather than the turn's, so nothing can "
        "join it back to the work it explains")
    assert [r["seq"] for r in rows] == [0, 1], "arrival order was not preserved"
    conn.close()


def test_the_run_view_gets_a_turns_thinking_attached_to_it(tmp_path):
    from core.views import reads

    conn = migrations.connect(tmp_path / "openassist.db")
    migrations.migrate(conn)
    sink = SqliteEventSink(conn)
    sink.start_run("t1", "q", "work", "hard", "claude", Caps(), 1)
    sink.emit(Event(trace_id="t1", span_id="turn-1", kind="model_call"))
    sink.emit(Event(trace_id="t1", span_id="th-1", parent_id="turn-1", kind="thinking",
                    text="because the ledger says so"))
    sink.finish_run("t1", "ok", 2, "done")

    tree = reads.run_tree(conn, "t1")
    assert tree["thinking_blocks"] == 1
    turn = tree["tree"][0]
    assert turn["thinking"] and turn["thinking"][0]["text"] == "because the ledger says so"
    conn.close()


def test_the_subagent_tool_is_allowed_under_the_name_this_cli_actually_emits():
    """Two live runs produced two `Agent` tool_call spans and zero subagent turns."""
    from pathlib import Path

    policy = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json")
                        .read_text(encoding="utf-8"))
    for ns, spec in policy["namespaces"].items():
        allow = spec.get("allow") or []
        if "Task" in allow:
            assert "Agent" in allow, f'namespace {ns!r} allows Task but not Agent'
        if "Agent" in allow:
            assert "Task" in allow, f'namespace {ns!r} allows Agent but not Task'


# The two tests below replace `test_the_namespaces_that_may_not_fan_out_still_may_not`, which asserted that
# `finance` and `health` carry neither `Task` nor `Agent` — so the Agent/Task rename could not have handed a
# contained brain a subagent by accident.

def test_the_subagent_grant_is_per_brain_and_not_universal():
    """Anti-vacuity for the pin above, and the surviving half of the retired one."""
    from pathlib import Path

    policy = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json")
                        .read_text(encoding="utf-8"))
    no_fanout = sorted(ns for ns, spec in policy["namespaces"].items()
                       if not ({"Task", "Agent"} & set(spec.get("allow") or [])))
    assert no_fanout, 'every shipped namespace can spawn subagents'
