"""Cost per completed task: the denominator, pinned before the number is trusted."""

from __future__ import annotations

from datetime import datetime

from core.views.reads import taskcost
from core.jobs.scheduler import queue as queue_mod
from tests.doubles import fresh_db


def _run(conn, trace, *, started, ended, status="ok", job=None, source="chat"):
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, ended_ts, status, "
        "session_id, job, source) VALUES (?,?,?,?,?,?,?,?,?,?,?)",
        (trace, "t", "work", "cheap", "ollama", started, ended, status, "s", job, source))


def _spend(conn, trace, cost, n=1, overhead=0):
    for i in range(n):
        conn.execute("INSERT INTO events (trace_id, span_id, ts, kind, cost, overhead) "
                     "VALUES (?, ?, 1, 'model_call', ?, ?)",
                     (trace, f"{trace}-{i}", cost, overhead))


def test_control_plane_overhead_does_not_inflate_per_task_spend(tmp_path):
    """A judge/critic/etc. call that fires inside a traced turn is stamped overhead = 1 by core/security/metered.py."""
    conn = fresh_db(tmp_path / "openassist.db")
    _run(conn, "turn", started=100, ended=900)   # one finished human task
    _spend(conn, "turn", 1.0)                    # the owner's $1.00 of work
    _spend(conn, "turn", 1.0, overhead=1)        # control-plane overhead on the trace
    conn.commit()

    got = taskcost.completed(conn, 0, 1_000)
    assert got["human"] == {"count": 1, "cost_usd": 1.0}


def test_a_retried_occurrence_is_one_task_with_both_attempts_spend(tmp_path):
    """Mutation-proved."""
    conn = fresh_db(tmp_path / "openassist.db")
    due = 1_000_000
    occurrence = queue_mod.claim(conn, "briefing", due)
    _run(conn, "attempt-1", started=due + 10, ended=due + 20, status="error", job="briefing", source=None)
    _spend(conn, "attempt-1", 1.2)
    queue_mod.finish(conn, occurrence, "failed", reason="boom")
    assert queue_mod.retry(conn, occurrence, max_attempts=2)
    _run(conn, "attempt-2", started=due + 30, ended=due + 40, job="briefing", source=None)
    _spend(conn, "attempt-2", 2.0)
    queue_mod.finish(conn, occurrence, "ok", trace_id="attempt-2")
    conn.execute("UPDATE job_runs SET finished_ts = ? WHERE id = ?", (due + 41, occurrence))
    conn.commit()

    got = taskcost.completed(conn, 0, due + 1_000)
    assert got["automation"] == {"count": 1, "cost_usd": 3.2}
    assert got["human"]["count"] == 0
    assert got["count"] == 1 and got["cost_usd"] == 3.2


def test_a_resumed_run_is_one_task_and_a_failed_one_is_none(tmp_path):
    conn = fresh_db(tmp_path / "openassist.db")
    _run(conn, "asked", started=100, ended=900)
    conn.execute("UPDATE runs SET resumed_count = 1 WHERE trace_id = 'asked'")
    _spend(conn, "asked", 0.4, n=3)             # before the pause, and after
    _run(conn, "gave-up", started=100, ended=500, status="error")
    _spend(conn, "gave-up", 3.0)
    _run(conn, "not-a-person", started=100, ended=500, source="bench")
    _spend(conn, "not-a-person", 0.2)
    failed = queue_mod.claim(conn, "briefing", 200)
    queue_mod.finish(conn, failed, "failed", trace_id="gave-up")
    conn.commit()

    got = taskcost.completed(conn, 0, 1_000)
    assert got["human"] == {"count": 1, "cost_usd": 1.2}
    assert got["automation"]["count"] == 0
    assert got["count"] == 1


def test_yesterday_is_the_owners_yesterday(tmp_path):
    conn = fresh_db(tmp_path / "openassist.db")
    now = datetime(2026, 9, 5, 9, 40).astimezone()
    yday_noon = int(now.replace(day=4, hour=12).timestamp() * 1000)
    today_noon = int(now.replace(hour=12).timestamp() * 1000)
    _run(conn, "yday", started=yday_noon, ended=yday_noon + 1)
    _run(conn, "today", started=today_noon - 3600_000, ended=today_noon - 3600_000 + 1)
    conn.commit()
    got = taskcost.yesterday(conn, now=now)
    assert got["count"] == 1 and got["human"]["count"] == 1


# merged from test_session_cost.py: `sessions.cost_of` — a conversation's worth and its cache honesty.

from core.sessions import store as sessions_mod

def _conn(tmp_path):
    c = fresh_db(tmp_path / "c.db")
    return c

def _event(conn, trace, **cols):
    keys = ", ".join(cols)
    marks = ", ".join("?" for _ in cols)
    conn.execute(
        f"INSERT INTO events (trace_id, span_id, kind, {keys}) "
        f"VALUES (?, 'sp', 'model_call', {marks})", (trace, *cols.values()))

def test_cache_efficiency_counts_the_write_half_of_the_input(tmp_path):
    conn = _conn(tmp_path)
    conn.execute("INSERT INTO sessions (id, created_ms, updated_ms, attribution) "
                 "VALUES ('s', 1, 1, 'unverified')")
    conn.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, "
                 "adapter, status) VALUES ('t', 's', 1, 'x', 'work', 'mid', 'ollama', 'ok')")
    # 100 fresh, 9,000 written to cache, 900 read from it: honest reuse is 900/10,000 = 9%,
    # not the 900/1,000 = 90% the old denominator reported.
    _event(conn, "t", tokens_in=100, cache_write=9_000, cache_read=900,
           cost=1.0)
    conn.commit()

    got = sessions_mod.cost_of(conn, "s")
    assert got["cache_write"] == 9_000
    assert abs(got["cache_efficiency"] - (900 / 10_000)) < 1e-9, (
        "cache_efficiency omitted cache_write and overstated reuse")

def test_no_input_is_none_not_a_division_by_zero(tmp_path):
    conn = _conn(tmp_path)
    conn.execute("INSERT INTO sessions (id, created_ms, updated_ms, attribution) "
                 "VALUES ('s', 1, 1, 'unverified')")
    got = sessions_mod.cost_of(conn, "s")
    assert got["cache_efficiency"] is None


# HUMAN_SOURCES' comment cited the deleted `core.views.eval.usage`

from pathlib import Path


def test_human_sources_names_the_live_runs_source_writers():
    """The tuple is the live contract: it names the writers that stamp `runs.source`, not a deleted module."""
    root = Path(taskcost.__file__).resolve().parents[3]
    writers = {
        "core/api/v1/chat.py": ('"chat"', '"api"'),
        "core/api/v1/openai_compat.py": ('"openai"',),
        "core/agent/loop/outcome.py": ('"cli"',),
    }
    for rel, literals in writers.items():
        text = (root / rel).read_text()
        for lit in literals:
            assert lit in text, f"{rel} no longer stamps {lit} as a human source"
    assert taskcost.HUMAN_SOURCES == ("chat", "openai", "cli", "api", "talk")
    assert "core.views.eval.usage" not in Path(taskcost.__file__).read_text()


def test_a_spoken_turn_counts_as_human_and_totals_reconcile_with_the_events(tmp_path):
    """The frontend stamps source="talk" on every voice turn (useChatTurn.ts); a turn the owner spoke is human work."""
    root = Path(taskcost.__file__).resolve().parents[3]
    assert 'source: "talk"' in (root / "frontend/src/kernel/lib/useChatTurn.ts").read_text()
    conn = fresh_db(tmp_path / "openassist.db")
    _run(conn, "typed", started=100, ended=200, source="chat")
    _run(conn, "spoken", started=100, ended=200, source="talk")
    _spend(conn, "typed", 0.5)
    _spend(conn, "spoken", 0.25)
    got = taskcost.completed(conn, 0, 1_000)
    ledger = conn.execute("SELECT SUM(cost) FROM events").fetchone()[0]
    assert got["human"]["count"] == 2
    assert got["cost_usd"] == ledger == 0.75
