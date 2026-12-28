"""The hosts a plugin call's room could reach ride the call (migration 122): the live `span` frame."""

from __future__ import annotations

from core.db.events import SqliteEventSink
from core.agent.loop.frames import span_frame
from core.views.reads import toolwhere
from core.views.reads.trace import steps_of
from core.sessions import transcript as transcript_mod
from core.types import Caps, Event

T0 = 1_000_000
GMAIL = ("gmail.googleapis.com", "www.googleapis.com")


def _start(conn, trace: str) -> SqliteEventSink:
    sink = SqliteEventSink(conn)
    sink.start_run(trace, "triage", "work", "cheap", "provider:custom", Caps(), T0, raw_prompt="triage", model="stub-large")
    return sink


def _tool(trace: str, span: str, tool: str, **extra) -> Event:
    return Event(trace_id=trace, span_id=span, parent_id="turn-1", kind="tool_call", ts=T0 + 10, tool=tool, allowed=1,
                 status="ok", latency_ms=20, input_summary="x", tool_input={"q": "x"}, **extra)


def _steps(conn, trace: str) -> dict[str, dict]:
    return {s["span_id"]: s for s in steps_of(conn, trace)["steps"] if s["kind"] == "tool_call"}


def test_a_plugin_call_carries_its_hosts_live_and_stored_and_a_local_one_carries_an_empty_list(db):
    sink = _start(db, "t-hosts")
    events = [
        _tool("t-hosts", "gmail", "mcp__google-workspace__search_gmail_messages", says="3 messages", hosts=GMAIL),
        _tool("t-hosts", "files", "mcp__filesystem__read_text_file", says="notes", hosts=()),
        _tool("t-hosts", "memory", "memory_search", says="a boat"),
    ]
    for event in events:
        sink.emit(event)
    sink.finish_run("t-hosts", "ok", T0 + 100, "done")

    stored = _steps(db, "t-hosts")
    assert stored["gmail"]["hosts"] == list(GMAIL)
    assert stored["files"]["hosts"] == [], "a room with no network is a claim: it stayed"
    assert "hosts" not in stored["memory"], "a built-in tool made no claim, so it is never written down as having stayed"
    for event in events:
        live = span_frame(event)
        assert live.get("hosts") == stored[event.span_id].get("hosts"), event.span_id
        assert ("hosts" in live) == ("hosts" in stored[event.span_id])


def test_a_plugin_call_that_said_nothing_still_keeps_where_it_could_have_gone(db):
    """The row is kept for the hosts, not only for the words: an empty answer from Gmail is a call that could have left."""
    sink = _start(db, "t-quiet")
    sink.emit(_tool("t-quiet", "gmail", "mcp__google-workspace__list_gmail_labels", says="", hosts=GMAIL))
    sink.finish_run("t-quiet", "ok", T0 + 100, "done")
    assert _steps(db, "t-quiet")["gmail"]["hosts"] == list(GMAIL)


def test_a_reloaded_turn_and_the_events_list_name_the_same_hosts(db):
    sink = _start(db, "t-reload")
    sink.emit(_tool("t-reload", "gmail", "mcp__google-workspace__search_gmail_messages", says="3", hosts=GMAIL))
    sink.emit(_tool("t-reload", "memory", "memory_search", says="a boat"))
    sink.finish_run("t-reload", "ok", T0 + 100, "done")

    work = {line["span_id"]: line for line in transcript_mod.work_by_trace(db, ["t-reload"])["t-reload"]}
    assert work["gmail"]["hosts"] == list(GMAIL) and "hosts" not in work["memory"]

    rows = [dict(r) for r in db.execute("SELECT id, trace_id, kind FROM events WHERE trace_id = 't-reload' AND kind = 'tool_call'")]
    toolwhere.where_for_events(db, rows)
    assert sorted(len(r.get("hosts", [])) for r in rows) == [0, 2]


def test_a_torn_hosts_value_loses_the_claim_and_not_the_row(db):
    sink = _start(db, "t-torn")
    sink.emit(_tool("t-torn", "gmail", "mcp__google-workspace__search_gmail_messages", says="3", hosts=GMAIL))
    sink.finish_run("t-torn", "ok", T0 + 100, "done")
    for torn in ("{not json", '{"a": 1}', "[1, 2]"):
        db.execute("UPDATE tool_outputs SET hosts = ? WHERE trace_id = 't-torn'", (torn,))
        step = _steps(db, "t-torn")["gmail"]
        assert "hosts" not in step and step["says"] == "3", torn
