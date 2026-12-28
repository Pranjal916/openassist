"""Log retention: runs and their traces past the owner's days are deleted, and nothing else."""

from __future__ import annotations

import pytest

from core.db.events import SqliteEventSink
from core.jobs import call_text_prune, log_prune
from core.views.eval import ledger as ledger_mod
from core.views.reads import occurrence_cost
from core.runs import cancel as cancel_mod
from core.settings import retention
from core.settings import store as settings_mod
from core.tools.settingtypes import BadValue
from core.types import Caps, Event
from tests.doubles import fresh_db

DAY = 86_400_000
NOW = 500 * DAY


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    return fresh_db(tmp_path / "m.db")


def _run(conn, trace_id, age_days, status="ok"):
    """A run that ended `age_days` ago with a model call, a tool call and everything a trace keeps for them."""
    then = NOW - age_days * DAY
    sink = SqliteEventSink(conn)
    sink.start_run(trace_id, "ask", "memory", "cheap", "agent", Caps(), then)
    sink.emit(Event(trace_id=trace_id, span_id=f"{trace_id}-m", kind="model_call", ts=then, provider="ollama", model="m", cost=0.25))
    sink.emit(Event(trace_id=trace_id, span_id=f"{trace_id}-t", kind="tool_call", ts=then, tool="read", input_summary="read /home/x/secret-plan.md",
                    tool_input={"path": "/home/x/secret-plan.md"}, says="the plan"))
    if status != "running":
        sink.finish_run(trace_id, status, then + 1, "done")
    else:
        conn.execute("UPDATE runs SET status = 'running' WHERE trace_id = ?", (trace_id,))
    with conn:
        conn.execute("INSERT INTO thinking (trace_id, span_id, seq, ts, text) VALUES (?, ?, 0, ?, 'hm')", (trace_id, f"{trace_id}-m", then))
        conn.execute("INSERT INTO checkpoints (trace_id, seq, kind, payload, ts) VALUES (?, 1, 'messages', '[]', ?)", (trace_id, then))
        conn.execute("INSERT INTO job_runs (job, scheduled_for, started_ts, finished_ts, trace_id, status) VALUES (?, ?, ?, ?, ?, 'ok')",
                     (f"job-{trace_id}", then, then, then + 1, trace_id))
        conn.execute("INSERT INTO operations (kind, label, started_ms, ended_ms, status, updated_ms, trace_id, detail) "
                     "VALUES ('chat', 'ask', ?, ?, 'ok', ?, ?, '{\"output\": \"the answer\"}')", (then, then + 1, then + 1, trace_id))


def _count(conn, table, trace_id):
    key = "trace_id"
    return conn.execute(f"SELECT COUNT(*) FROM {table} WHERE {key} = ?", (trace_id,)).fetchone()[0]


TRACE_TABLES = ("runs", "thinking", "checkpoints", "tool_inputs", "tool_outputs", "job_runs", "operations")


def test_the_default_is_ninety_days_and_the_choices_are_thirty_ninety_and_a_year():
    assert retention.LOG_CHOICES == (30, 90, 365) and retention.LOG_DEFAULT == 90


def test_a_run_past_the_days_goes_with_its_trace_and_one_inside_them_stays_whole(conn):
    settings_mod.set_value(conn, "retention.logs_days", 30)
    _run(conn, "old", 40)
    _run(conn, "fresh", 10)
    said = log_prune.run(conn, now=NOW)
    assert "1 run" in said and "30 days" in said
    for table in TRACE_TABLES:
        assert _count(conn, table, "old") == 0, table
        assert _count(conn, table, "fresh") >= 1, table      # CONTROL: the window is honoured, not everything emptied


def test_the_ledger_stays_but_loses_the_words_of_what_a_tool_read(conn):
    settings_mod.set_value(conn, "retention.logs_days", 30)
    _run(conn, "old", 40)
    log_prune.run(conn, now=NOW)
    rows = conn.execute("SELECT kind, cost, input_summary FROM events WHERE trace_id = 'old' ORDER BY id").fetchall()
    assert [r["kind"] for r in rows] == ["model_call", "tool_call"]
    assert rows[0]["cost"] == 0.25                      # what it cost is still counted in Usage
    assert rows[1]["input_summary"] is None                    # what it read is not


#: Every status a run can be in before it is over, from the lists the stop and the rail read: a new state joins one of them and this follows.
NOT_OVER = [*cancel_mod.UNSETTLED, *cancel_mod.PARKED]


def _in(conn, trace_id, age_days, status):
    _run(conn, trace_id, age_days)
    conn.execute("UPDATE runs SET status = ? WHERE trace_id = ?", (status, trace_id))


def test_the_states_a_run_can_be_waiting_in_are_the_ones_the_stop_knows():
    assert set(NOT_OVER) == {"queued", "running", "needs_approval", "needs_spec"}      # the plan held for the owner is one of them


@pytest.mark.parametrize("status", NOT_OVER)
def test_a_run_that_is_not_settled_is_never_pruned_however_old(conn, status):
    settings_mod.set_value(conn, "retention.logs_days", 30)
    _in(conn, "live", 400, status)
    log_prune.run(conn, now=NOW)
    for table in ("runs", "checkpoints", "thinking", "tool_inputs", "job_runs"):
        assert _count(conn, table, "live") >= 1, table


@pytest.mark.parametrize("status", ["ok", "error", "refused", "denied", "cancelled", "abandoned", "failed"])
def test_a_run_that_is_over_goes_with_its_window_in_whatever_way_it_ended(conn, status):
    settings_mod.set_value(conn, "retention.logs_days", 30)
    _in(conn, "over", 400, status)
    log_prune.run(conn, now=NOW)
    assert _count(conn, "runs", "over") == 0                  # CONTROL: the list above is not "everything"


def test_a_run_that_holds_an_undecided_card_stays(conn):
    settings_mod.set_value(conn, "retention.logs_days", 30)
    _run(conn, "held", 400)
    conn.execute("INSERT INTO approvals (trace_id, span_id, tool, requested_at) VALUES ('held', 'held-t', 'mcp__x__y', ?)", (NOW - 400 * DAY,))
    log_prune.run(conn, now=NOW)
    assert _count(conn, "runs", "held") == 1
    conn.execute("UPDATE approvals SET decided_at = ?, decision = 'denied'", (NOW,))
    log_prune.run(conn, now=NOW)
    assert _count(conn, "runs", "held") == 0                   # decided, so the card no longer needs the run


def test_the_default_applies_when_nothing_is_chosen_and_nothing_under_thirty_days_is_ever_pruned(conn):
    _run(conn, "mid", 60)
    _run(conn, "ancient", 100)
    log_prune.run(conn, now=NOW)
    assert _count(conn, "runs", "mid") == 1 and _count(conn, "runs", "ancient") == 0      # 90 by default
    with pytest.raises(BadValue):
        settings_mod.set_value(conn, "retention.logs_days", 1)                 # the lever refuses a number under the floor ...
    conn.execute("INSERT INTO settings (scope, scope_id, key, json, updated_ms) VALUES ('global', '', 'retention.logs_days', '1', 0)")
    _run(conn, "week", 7)
    log_prune.run(conn, now=NOW)
    assert _count(conn, "runs", "week") == 1                   # ... and one already stored reads as the floor, 30


def test_an_unreadable_lever_prunes_nothing(conn):
    settings_mod.set_value(conn, "retention.logs_days", 30)
    _run(conn, "old", 40)
    conn.execute("UPDATE settings SET json = 'not json' WHERE key = 'retention.logs_days'")
    with pytest.raises(RuntimeError, match="retention.logs_days"):
        log_prune.run(conn, now=NOW)
    assert _count(conn, "runs", "old") == 1


def test_the_daily_job_does_both_prunes_and_says_the_audit_chain_is_kept(conn):
    settings_mod.set_value(conn, "retention.logs_days", 30)
    _run(conn, "old", 40)
    said = call_text_prune.run(conn, now=NOW)
    assert "1 run" in said and "audit chain" in said
    assert _count(conn, "runs", "old") == 0


def test_what_a_pruned_run_cost_stays_in_the_usage_total_but_not_in_its_by_task_split_and_the_words_say_so(conn):
    """The ledger sums `events`, which stay; By task joins `runs` by job, which goes with the run. The lever's own sentence must not promise the split."""
    settings_mod.set_value(conn, "retention.logs_days", 30)
    _run(conn, "old", 40)
    conn.execute("UPDATE runs SET job = 'nightly' WHERE trace_id = 'old'")
    window = (NOW - 100 * DAY, NOW)
    assert [t["name"] for t in occurrence_cost.by_job(conn, *window)] == ["nightly"]
    log_prune.run(conn, now=NOW)
    assert ledger_mod.compute(conn, *window).cost == 0.25            # the total is what Usage sums, and it is whole
    assert occurrence_cost.by_job(conn, *window) == []               # a task's own figure left with its run
    said = settings_mod.REGISTRY[retention.LOG_KEY].help
    assert "total" in said and "By task" in said, said
