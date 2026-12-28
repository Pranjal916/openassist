"""The questions that no run was ever recorded for."""

from __future__ import annotations


from core.agent.loop import reap as reap_mod
from core.memory.app import unanswered
from core.types import now_ms


def _session(db, session_id="sess-1", *, ns="work"):
    # `attribution` is named because the column's own DEFAULT is 'owner' and migration
    # 068's trigger aborts that. Nothing here turns on the value, only on the row existing.
    db.execute("INSERT INTO sessions (id, ns, created_ms, updated_ms, attribution) "
               "VALUES (?,?,?,?,'unverified')",
               (session_id, ns, now_ms(), now_ms()))
    db.commit()
    return session_id


def _run(db, trace_id, *, status="running", started=None, task="do the thing",
         cap_wall=None, ns="work"):
    db.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
        "cap_max_wall_s) VALUES (?,?,?,?,?,?,?,?)",
        (trace_id, task, ns, "cheap", "test", started or now_ms(), status, cap_wall))
    db.commit()


def _event(db, trace_id, *, ts=None):
    db.execute(
        "INSERT INTO events (trace_id, span_id, ts, kind, provider, model, tier, "
        "tokens_in, tokens_out, cache_read, cache_write, cost, cost, "
        "ns, latency_ms, status) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (trace_id, f"span-{ts}", ts or now_ms(), "model_call", "test", "m", "cheap",
         1, 1, 0, 0, 0.0, 0.0, "work", 1, "ok"))
    db.commit()


def test_a_question_whose_run_was_never_recorded_still_gets_an_answer(db):
    """The case both reapers are structurally blind to."""
    session_id = _session(db, "sess-no-run")
    db.execute("INSERT INTO messages (session_id, seq, role, content, created_ms) "
               "VALUES (?,?,?,?,?)",
               (session_id, 0, "user", "whats the plan for the day",
                now_ms() - 11 * 24 * 3_600_000))
    db.commit()

    assert reap_mod.reap_runs(db) == [], "there is no run here — that is the premise"
    assert unanswered.explain_unanswered(db) == [session_id]

    rows = db.execute("SELECT role, content, status FROM messages WHERE session_id = ? "
                      "ORDER BY seq", (session_id,)).fetchall()
    assert [r["role"] for r in rows] == ["user", "assistant"]
    assert "never answered" in rows[1]["content"]
    assert "No run was recorded" in rows[1]["content"], 'it must say WHICH failure this was, not just that one happened'
    assert rows[1]["status"] == "abandoned", "and never read as a normal answer"


def test_a_question_asked_a_moment_ago_is_pending_not_abandoned(db):
    """The floor."""
    session_id = _session(db, "sess-just-asked")
    # Five minutes, not `now_ms()`.
    db.execute("INSERT INTO messages (session_id, seq, role, content, created_ms) "
               "VALUES (?,?,?,?,?)",
               (session_id, 0, "user", "just asked", now_ms() - 5 * 60 * 1000))
    db.commit()

    assert unanswered.explain_unanswered(db) == []
    assert db.execute("SELECT COUNT(*) AS n FROM messages WHERE session_id = ?",
                      (session_id,)).fetchone()["n"] == 1


def test_a_question_whose_run_is_still_going_is_left_alone(db):
    """An old question with a live run is pending, and the reapers own that case."""
    session_id = _session(db, "sess-in-flight")
    old = now_ms() - 3 * 3_600_000
    _run(db, "trace-inflight", started=old)
    _event(db, "trace-inflight")  # a heartbeat now, so the reaper leaves it running
    db.execute("INSERT INTO messages (session_id, seq, role, content, trace_id, created_ms) "
               "VALUES (?,?,?,?,?,?)",
               (session_id, 0, "user", "a slow one", "trace-inflight", old))
    db.commit()

    assert unanswered.explain_unanswered(db) == []


def test_an_answered_conversation_is_never_revisited(db):
    """Only conversations whose LAST message is the owner's."""
    session_id = _session(db, "sess-done")
    old = now_ms() - 3 * 3_600_000
    db.executemany(
        "INSERT INTO messages (session_id, seq, role, content, created_ms) VALUES (?,?,?,?,?)",
        [(session_id, 0, "user", "a question", old),
         (session_id, 1, "assistant", "a real answer", old)])
    db.commit()

    assert unanswered.explain_unanswered(db) == []


def test_explaining_twice_does_not_stack_up_bubbles(db):
    """It runs at every serve startup, and a deployment may restart often."""
    session_id = _session(db, "sess-twice")
    db.execute("INSERT INTO messages (session_id, seq, role, content, created_ms) "
               "VALUES (?,?,?,?,?)",
               (session_id, 0, "user", "asked once", now_ms() - 3 * 3_600_000))
    db.commit()

    assert unanswered.explain_unanswered(db) == [session_id]
    assert unanswered.explain_unanswered(db) == []
    assert db.execute("SELECT COUNT(*) AS n FROM messages WHERE session_id = ?",
                      (session_id,)).fetchone()["n"] == 2
