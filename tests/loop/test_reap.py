"""One bad trace must not un-reap every other trace the sweep already closed."""

from __future__ import annotations

import logging
import sqlite3

from core.db import migrate as migrations
from core.agent.loop import reap as reap_mod
from core.types import now_ms

_DEAD_PID = 999999999  # no such process; os.kill answers ProcessLookupError


def _stale_run(db, trace_id, *, cap_wall_s=600, parent=None):
    """A run whose process died without closing it: heartbeat older than its cap."""
    started = now_ms() - 3_600_000
    db.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
        "cap_max_wall_s, parent_trace_id) VALUES (?,?,?,?,?,?,?,?,?)",
        (trace_id, "ask", "work", "cheap", "test", started, "running", cap_wall_s, parent))
    db.commit()


def _orphan(db, trace_id):
    """A run whose owning process is provably gone, on operations-row evidence."""
    past = now_ms() - 3_600_000
    db.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        (trace_id, "task", "work", "cheap", "test", past, "running"))
    db.execute(
        "INSERT INTO operations (kind, label, started_ms, status, pid, updated_ms, "
        "trace_id, writer) VALUES ('chat', 'x', ?, 'running', ?, ?, ?, NULL)",
        (past, _DEAD_PID, past, trace_id))
    db.commit()


def _poison_explanation(monkeypatch, bad_trace):
    """Raise sqlite3.Error out of _explain_to_the_reader for one trace only."""
    real = reap_mod._explain_to_the_reader

    def boom(conn, trace_id, reason, *rest):
        if trace_id == bad_trace:
            raise sqlite3.OperationalError("the explanation's own read failed")
        return real(conn, trace_id, reason, *rest)

    monkeypatch.setattr(reap_mod, "_explain_to_the_reader", boom)


def _statuses_on_a_fresh_connection(tmp_path):
    """What actually committed — the sweep's conn would see its own uncommitted writes."""
    fresh = migrations.connect(tmp_path / "test.db")
    try:
        return {r["trace_id"]: r["status"]
                for r in fresh.execute("SELECT trace_id, status FROM runs")}
    finally:
        fresh.close()


def test_a_bad_explanation_for_one_trace_does_not_unreap_the_other(db, tmp_path,
                                                                   monkeypatch, caplog):
    """reap_runs: the sweep commits what it closed, and names the bad trace."""
    _stale_run(db, "t1")
    _stale_run(db, "t2")
    _poison_explanation(monkeypatch, "t1")

    with caplog.at_level(logging.ERROR):
        reaped = reap_mod.reap_runs(db)

    assert sorted(reaped) == ["t1", "t2"]
    statuses = _statuses_on_a_fresh_connection(tmp_path)
    assert statuses["t1"] == "abandoned" and statuses["t2"] == "abandoned"
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert any("t1" in r.getMessage() for r in errors), 'the bad trace is logged naming the trace, not swallowed'


def test_a_bad_explanation_for_one_orphan_does_not_unreap_the_other(db, tmp_path,
                                                                    monkeypatch, caplog):
    """reap_orphans: same per-trace guarantee, same commit, same named log."""
    _orphan(db, "o1")
    _orphan(db, "o2")
    _poison_explanation(monkeypatch, "o1")

    with caplog.at_level(logging.ERROR):
        reaped = reap_mod.reap_orphans(db)

    assert sorted(reaped) == ["o1", "o2"]
    statuses = _statuses_on_a_fresh_connection(tmp_path)
    assert statuses["o1"] == "abandoned" and statuses["o2"] == "abandoned"
    errors = [r for r in caplog.records if r.levelno == logging.ERROR]
    assert any("o1" in r.getMessage() for r in errors), 'the bad trace is logged naming the trace, not swallowed'


def test_a_stopped_then_crashed_run_is_closed_cancelled_not_abandoned(db, monkeypatch):
    from core.runs import cancel as cancel_mod

    told = []
    real = reap_mod._explain_to_the_reader
    monkeypatch.setattr(reap_mod, "_explain_to_the_reader",
                        lambda conn, tid, reason, status="abandoned": (
                            told.append((tid, reason, status)), real(conn, tid, reason, status))[1])
    _orphan(db, "t-stopped")
    _stale_run(db, "t-stale-stopped")
    for tid in ("t-stopped", "t-stale-stopped"):
        db.execute("UPDATE runs SET cancel_requested_ms = ? WHERE trace_id = ?", (now_ms(), tid))
        # the crashed leg did work: an event after the run started, so it has a clock to record
        start = db.execute("SELECT started_ts FROM runs WHERE trace_id = ?", (tid,)).fetchone()[0]
        db.execute("INSERT INTO events (trace_id, span_id, kind, ts, latency_ms, status) "
                   "VALUES (?, ?, 'model_call', ?, 0, 'ok')", (tid, tid + "-s", start + 5_000))
    db.commit()
    reap_mod.reap_orphans(db)
    reap_mod.reap_runs(db)
    sentence = cancel_mod.stopped_underneath_a_dead_process()
    for tid in ("t-stopped", "t-stale-stopped"):
        row = db.execute("SELECT status, output FROM runs WHERE trace_id = ?", (tid,)).fetchone()
        assert row["status"] == "cancelled"
        assert row["output"] == sentence
        assert (tid, sentence, "cancelled") in told, "the reader is told, with the stop sentence"
        crash = db.execute("SELECT latency_ms FROM events WHERE trace_id = ? AND kind = "
                           "'model_call' AND status = 'error'", (tid,)).fetchone()
        assert crash and crash["latency_ms"] == 5_000, "the crashed leg's wall clock is kept"


class _FailsTheUpdateFor:
    """A connection whose status UPDATE raises for one trace; everything else passes through."""

    def __init__(self, conn, bad_trace):
        self._conn, self._bad = conn, bad_trace

    def execute(self, sql, params=()):
        if sql.lstrip().startswith("UPDATE runs SET status = 'abandoned'") and self._bad in params:
            raise sqlite3.OperationalError("disk I/O error")
        return self._conn.execute(sql, params)

    def __getattr__(self, name):
        return getattr(self._conn, name)

    def __enter__(self):
        return self._conn.__enter__()

    def __exit__(self, *exc):
        return self._conn.__exit__(*exc)


def _queued_subagent(db, trace_id, parent="p"):
    """A queued subagent whose parent's operations row names a dead process."""
    past = now_ms() - 3_600_000
    db.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
        "parent_trace_id) VALUES (?,?,?,?,?,?,?,?)",
        (trace_id, "task", "work", "cheap", "test", past, "queued", parent))
    db.commit()


class _FailsTheSecondStopCas(_FailsTheUpdateFor):
    """A connection whose second stop CAS raises, whichever row the sweep visits second: inside
    settle_orphaned_stop's own `with conn:`, so the rollback it triggers is the real one and
    the first row's close is pending when it happens."""

    def __init__(self, conn):
        self._conn, self.cas_calls = conn, 0

    def execute(self, sql, params=()):
        if sql.lstrip().startswith("UPDATE runs SET status = ?, ended_ts = COALESCE"):
            self.cas_calls += 1
            if self.cas_calls == 2:
                raise sqlite3.OperationalError("database is locked")
        return self._conn.execute(sql, params)


def _status(db, trace_id):
    return db.execute("SELECT status FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()[0]


def _assert_first_visited_close_survived(db, failing, reaped, caplog, ids):
    assert failing.cas_calls == 2
    (first,) = reaped
    (second,) = set(ids) - {first}
    assert any(second in r.getMessage() for r in caplog.records if r.levelno == logging.ERROR)
    fresh = sqlite3.connect(db.execute("PRAGMA database_list").fetchone()[2])
    fresh.row_factory = sqlite3.Row
    assert _status(fresh, first) == "abandoned"
    fresh.close()


def test_a_failing_stop_cas_does_not_undo_the_earlier_runs_close(db, caplog):
    # child rows skip settle_turn's own commit, so only reap_runs' commit saves the first close
    _stale_run(db, "t1", parent="p")
    _stale_run(db, "t2", parent="p")
    failing = _FailsTheSecondStopCas(db)
    with caplog.at_level(logging.ERROR):
        reaped = reap_mod.reap_runs(failing)
    _assert_first_visited_close_survived(db, failing, reaped, caplog, ["t1", "t2"])


def test_a_failing_stop_cas_does_not_undo_the_earlier_subagents_close(db, caplog):
    _orphan(db, "p")
    _queued_subagent(db, "c1")
    _queued_subagent(db, "c2")
    failing = _FailsTheSecondStopCas(db)
    with caplog.at_level(logging.ERROR):
        reaped = reap_mod.reap_orphans(failing, subagents_only=True)
    _assert_first_visited_close_survived(db, failing, reaped, caplog, ["c1", "c2"])


class _SettlesBeforeClaim(_FailsTheUpdateFor):
    """A connection whose run settles ok between the reaper's SELECT and its claim UPDATE."""

    def __init__(self, conn, trace_id):
        self._conn, self._trace_id = conn, trace_id

    def execute(self, sql, *args):
        if sql.startswith("UPDATE runs SET status = 'abandoned'"):
            self._conn.execute("UPDATE runs SET status = 'ok' WHERE trace_id = ?",
                               (self._trace_id,))
        return self._conn.execute(sql, *args)


def _a_leg_with_a_later_event(db, trace_id):
    """A closed leg (boundary row) and a later ok row: a crash record WOULD be due for it."""
    started = db.execute("SELECT started_ts FROM runs WHERE trace_id = ?",
                         (trace_id,)).fetchone()[0]
    for span, ts, status in (("b", started + 1000, "error"), ("l", started + 5000, "ok")):
        db.execute("INSERT INTO events (trace_id, span_id, kind, ts, status) "
                   "VALUES (?, ?, 'model_call', ?, ?)", (trace_id, span, ts, status))
    db.commit()


def _wrote_nothing_for(db, trace_id):
    events = db.execute("SELECT COUNT(*) FROM events WHERE trace_id = ? AND kind IN "
                        "('model_call', 'error')", (trace_id,)).fetchone()[0]
    events -= 2  # the two seeded rows
    messages = db.execute("SELECT COUNT(*) FROM messages WHERE trace_id = ?",
                          (trace_id,)).fetchone()[0]
    status = db.execute("SELECT status FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()[0]
    return events == 0 and messages == 0 and status == "ok"


def test_reap_runs_writes_nothing_for_a_run_that_settled_before_the_claim(db):
    _stale_run(db, "s1")
    _a_leg_with_a_later_event(db, "s1")
    reaped = reap_mod.reap_runs(_SettlesBeforeClaim(db, "s1"))
    assert reaped == [] and _wrote_nothing_for(db, "s1")


def test_reap_orphans_writes_nothing_for_a_run_that_settled_before_the_claim(db):
    _orphan(db, "s2")
    _a_leg_with_a_later_event(db, "s2")
    reaped = reap_mod.reap_orphans(_SettlesBeforeClaim(db, "s2"))
    assert reaped == [] and _wrote_nothing_for(db, "s2")


def test_a_failed_status_update_for_one_trace_does_not_stop_reap_runs(db, tmp_path, caplog):
    _stale_run(db, "t1")
    _stale_run(db, "t2")

    with caplog.at_level(logging.ERROR):
        assert reap_mod.reap_runs(_FailsTheUpdateFor(db, "t1")) == ["t2"]

    statuses = _statuses_on_a_fresh_connection(tmp_path)
    assert statuses["t1"] == "running" and statuses["t2"] == "abandoned"
    assert any("t1" in r.getMessage() for r in caplog.records if r.levelno == logging.ERROR)


def test_a_failed_status_update_for_one_trace_does_not_stop_reap_orphans(db, tmp_path, caplog):
    _orphan(db, "o1")
    _orphan(db, "o2")

    with caplog.at_level(logging.ERROR):
        assert reap_mod.reap_orphans(_FailsTheUpdateFor(db, "o1")) == ["o2"]

    statuses = _statuses_on_a_fresh_connection(tmp_path)
    assert statuses["o1"] == "running" and statuses["o2"] == "abandoned"
    assert any("o1" in r.getMessage() for r in caplog.records if r.levelno == logging.ERROR)


def test_a_run_gone_mid_continuation_keeps_the_answer_a_message_came_in_behind(db):
    """The owner read the answer before their message; a reaped run writes it above the reason, not only the reason."""
    from core.agent.loop import replay as replay_mod
    from core.sessions import store as sessions_mod

    session = sessions_mod.create(db, title="t")
    asked = sessions_mod.append(db, session.id, "user", "list every file")
    _stale_run(db, "t1")
    db.execute("UPDATE runs SET conversation_id = ?, anchor_message_id = ? WHERE trace_id = 't1'", (session.id, asked.id))
    db.commit()
    replay_mod.checkpoint(db, "t1", "folded", "First answer.")

    reap_mod.reap_runs(db)

    answer = [m.content for m in sessions_mod.messages_of(db, session.id) if m.role == "assistant"]
    assert len(answer) == 1 and answer[0].startswith("First answer.\n\n"), answer
