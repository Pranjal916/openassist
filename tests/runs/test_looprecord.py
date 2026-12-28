"""What a run on the owned loop writes down about what it did."""

from __future__ import annotations

import time

import pytest

from core.runs import record as looprecord
from core.types import Context, Task
from tests.doubles import fresh_db


class _Call:
    def __init__(self, name="read_note", args=None, cid="span-1"):
        self.name, self.arguments, self.id = name, args or {"path": "a.md"}, cid


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    c = fresh_db(tmp_path / "openassist.db")
    yield c
    c.close()


def test_the_latency_is_the_calls_own_and_not_the_runs():
    """**THE BUG THIS DOCSTRING RECORDS.** `began` used to be the RUN's start."""
    began = time.monotonic() - 0.05
    event = looprecord.tool_event(
        _Call(), Task(prompt="p", ns="work"), Context(trace_id="t"),
        "parent", began, allowed=1, status="ok",
        provider="ollama", model="m", tier="cheap")
    assert 20 <= event.latency_ms < 5_000, event.latency_ms


def test_the_row_says_what_the_call_was_asked_to_do():
    """A reviewer's complaint: the row still says bash."""
    event = looprecord.tool_event(
        _Call(args={"path": "notes/todo.md"}), Task(prompt="p", ns="work"),
        Context(trace_id="t"), "parent", time.monotonic(), allowed=1, status="ok",
        provider="ollama", model="m", tier="cheap")
    assert event.input_summary
    assert "todo" in event.input_summary


def test_the_row_carries_the_call_id_as_its_span():
    """The join every audit reconciliation depends on."""
    event = looprecord.tool_event(
        _Call(cid="abc"), Task(prompt="p", ns="work"), Context(trace_id="t"),
        "parent", time.monotonic(), allowed=0, status="denied",
        provider="ollama", model="m", tier="cheap")
    assert event.span_id == "abc" and event.parent_id == "parent"
    assert event.allowed == 0 and event.status == "denied"


def test_a_run_with_no_conversation_excludes_nothing(conn):
    """A job run has none, and "" excludes nothing."""
    assert looprecord.conversation_of(conn, "no-such-trace") == ""


def test_the_conversation_is_read_off_the_run_row(conn):
    """Through a REAL session, because `runs.conversation_id` carries a foreign key."""
    from core.sessions import store as sessions_mod

    session = sessions_mod.create(conn, title="t")
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
        "conversation_id) VALUES (?, 'a task', 'work', 'cheap', 'ollama', 1, 'ok', ?)",
        ("t-1", session.id))
    conn.commit()
    assert looprecord.conversation_of(conn, "t-1") == session.id


def test_the_plugin_tools_a_conversation_listed_are_its_own_run_by_run_this_run_last_and_a_run_with_none_or_no_ledger_has_none(conn):
    from core.sessions import store as sessions_mod

    mine, theirs = sessions_mod.create(conn, title="a").id, sessions_mod.create(conn, title="b").id
    for trace, chat in (("t-1", mine), ("t-2", mine), ("t-3", theirs), ("t-4", mine)):
        conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, conversation_id) "
                     "VALUES (?, 'a task', 'work', 'cheap', 'ollama', 1, 'ok', ?)", (trace, chat))
    for ts, trace, tool in ((1, "t-1", "mcp__a__x"), (2, "t-1", "bash"), (3, "t-2", "mcp_a_not_a_plugin_tool"), (4, "t-2", "mcp__a__y"),
                            (5, "t-2", "find"), (6, "t-2", "mcp__a__x"), (7, "t-3", "mcp__a__z")):
        cur = conn.execute("INSERT INTO events (trace_id, span_id, ts, kind, tool, allowed) VALUES (?, ?, ?, 'tool_call', ?, 1)", (trace, f"s{ts}", ts, tool))
        if tool == "find":
            conn.execute("INSERT INTO tool_outputs (event_id, span_id, trace_id, output) VALUES (?, ?, ?, 'mcp__a__w mcp__a__v')", (cur.lastrowid, f"s{ts}", trace))
    conn.commit()

    x, y = ("mcp__a__x", True), ("mcp__a__y", True)
    assert looprecord.plugin_tools_listed(conn, "t-2") == [[x], [y, x]], "this conversation's, a built-in tool and another chat's left out"
    assert looprecord.plugin_tools_listed(conn, "t-2", "find", str.split) == [[x], [y, ("mcp__a__w", False), ("mcp__a__v", False), x]], (
        "what the search answer loaded, at its place, marked as not called")
    assert looprecord.plugin_tools_listed(conn, "t-4") == [[x], [y, x], []], "a run that listed nothing yet is still the last"
    assert looprecord.plugin_tools_listed(conn, "no-such-trace") == []
    conn.execute("DROP TABLE events")
    assert looprecord.plugin_tools_listed(conn, "t-2") == [], "an unreadable ledger costs the offer, not the turn"


def test_an_unreadable_runs_table_costs_the_exclusion_and_not_the_turn(conn):
    conn.execute("DROP TABLE runs")
    conn.commit()
    assert looprecord.conversation_of(conn, "t-1") == ""


def test_the_newest_decision_is_the_one_a_resume_runs_under(conn):
    """A retried run can hold the same span more than once."""
    for i in (1, 2):
        conn.execute(
            "INSERT INTO approvals (trace_id, span_id, rule, requested_at, decided_at) "
            "VALUES (?, ?, 'r', 1, ?)", ("t", "s", i))
    conn.commit()
    rows = conn.execute("SELECT id FROM approvals ORDER BY id DESC").fetchall()
    assert looprecord.approval_id_for(conn, "t", "s") == str(rows[0]["id"])


def test_an_undecided_approval_is_not_one_to_run_under(conn):
    conn.execute("INSERT INTO approvals (trace_id, span_id, rule, requested_at) "
                 "VALUES ('t', 's', 'r', 1)")
    conn.commit()
    assert looprecord.approval_id_for(conn, "t", "s") is None


def test_a_failure_without_a_sentence_is_refused_by_recorded():
    """A failed call is recorded `error` with its reason — and one with nothing to say is refused."""
    with pytest.raises(ValueError, match="no sentence"):
        looprecord.recorded(looprecord.ToolResult("  \n", "exception"))
    with pytest.raises(ValueError, match="no sentence"):
        looprecord.recorded(looprecord.ToolResult("", "timeout"))

    failed = looprecord.recorded(looprecord.ToolResult("Tool x failed: boom", "exception"))
    assert failed == {"status": "error", "says": "Tool x failed: boom", "reason": "exception"}
    assert looprecord.recorded(looprecord.ToolResult("")) == {
        "status": "ok", "says": "", "reason": None}


def test_a_reason_outside_the_vocabulary_is_refused_at_the_source():
    """The vocabulary is closed: a reader branches on these six words."""
    with pytest.raises(ValueError, match="not one of"):
        looprecord.ToolResult("it went wrong", "went_wrong")
    for reason in looprecord.TOOL_FAILURES:
        assert looprecord.recorded(looprecord.ToolResult("why", reason))["reason"] == reason


def test_a_failed_calls_reason_is_kept_beside_its_output(conn):
    """Migration 096 and the sink: a failed call's reason lands on its own `tool_outputs` row beside the sentence."""
    from core.db.events import SqliteEventSink
    from core.types import Caps

    sink = SqliteEventSink(conn)
    sink.start_run("t-why", "weather?", "work", "cheap", "provider:custom", Caps(), 1)
    task, ctx = Task(prompt="weather?", ns="work"), Context(trace_id="t-why")
    for cid, result in (("c-refused", looprecord.ToolResult(
                            "Search: the search engine refused (HTTP 403).", "search_refused")),
                        ("c-found", looprecord.ToolResult("Search results from a host."))):
        sink.emit(looprecord.tool_event(
            _Call(name="web_search", args={"query": "weather"}, cid=cid), task, ctx, "turn",
            time.monotonic(), allowed=1, provider="ollama", model="m", tier="cheap",
            **looprecord.recorded(result)))

    kept = {row["span_id"]: (row["output"], row["reason"]) for row in conn.execute(
        "SELECT span_id, output, reason FROM tool_outputs WHERE trace_id = 't-why'")}
    assert kept == {
        "c-refused": ("Search: the search engine refused (HTTP 403).", "search_refused"),
        "c-found": ("Search results from a host.", None)}
    statuses = dict(conn.execute(
        "SELECT span_id, status FROM events WHERE trace_id = 't-why' AND kind = 'tool_call'"))
    assert statuses == {"c-refused": "error", "c-found": "ok"}


def test_an_exhausted_turn_says_the_sentence_first_and_keeps_what_the_tools_returned(monkeypatch):
    monkeypatch.setenv("OPENASSIST_KEPT_OUTPUT_CHARS", "10")
    steps = [("bash", {"command": "ls"}, "exit 0\nalpha\nbeta\ngamma\ndelta")]
    line = looprecord.exhausted_ending(steps, "This model is busy right now.", detail="no model in the chain answered — m: slow")
    first, second, rest = line.split("\n\n", 2)
    assert first == "This model is busy right now.", "the sentence is the first paragraph, alone"
    assert second == "no model in the chain answered — m: slow", "the chain's account is the second, behind Why"
    assert "but could not compose the answer." in rest
    assert "```\nexit 0\nalp…\n```" in line and "delta" not in line
    assert "Tap retry" not in line, "the retry is the thread's button, not a sentence"


def test_the_chains_account_rides_on_the_sentence_even_with_no_tool_work_and_never_twice():
    assert looprecord.exhausted_ending([], "Sentence.", detail="The account.") == "Sentence.\n\nThe account."
    assert looprecord.exhausted_ending([], "Same.", detail="Same.") == "Same."


def test_with_no_tool_work_the_ending_is_the_bare_line():
    assert looprecord.exhausted_ending([], "no model in the chain answered") == \
        "no model in the chain answered"


def test_kept_tool_output_is_fenced_so_it_cannot_style_the_reply():
    steps = [("web_fetch", {"url": "https://x.example/"}, "[evil](http://e.example) ```\n# big")]
    line = looprecord.exhausted_ending(steps, "no model answered")
    assert "\n````\n[evil](http://e.example) ```\n# big\n````" in line

