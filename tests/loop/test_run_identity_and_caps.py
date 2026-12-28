"""Four findings from the expert sweep, each about a key or a status that lost information."""

from __future__ import annotations


import pytest

from core.agent.loop import replay as replay_mod
from core.agent.loop import resume as resume_mod
from core.agent.loop import run as run_mod
from core.agent.loop import contextpin as contextpin_mod
from tests.doubles import fresh_db


@pytest.fixture
def conn(tmp_path):
    db = fresh_db(tmp_path / "openassist.db")
    yield db
    db.close()


def test_a_pinned_note_carries_the_brain_it_came_from(conn):
    """Two brains hold the same relative path."""
    # `attribution` named: the column default is 'owner', which migration 068 refuses.
    conn.execute("INSERT INTO sessions (id, title, created_ms, updated_ms, attribution) "
                 "VALUES ('s1', 't', 1, 1, 'unverified')")
    for ns in ("work", "finance"):
        conn.execute(
            "INSERT INTO notes (ns, path, title, body, sha256, bytes, indexed_ts, origin)"
            " VALUES (?, 'Life/index.md', ?, 'b', 'x', 1, 1, 'test')", (ns, f"{ns} index"))
    conn.commit()

    contextpin_mod.pin_context(conn, "s1", "BLOCK",
                             [{"ns": "finance", "path": "Life/index.md"}], "work")
    got = contextpin_mod.pinned_context(conn, "s1", "work")

    assert got is not None
    _block, notes = got
    assert notes == [{"ns": "finance", "path": "Life/index.md"}], (
        "the pinned note's brain did not survive the round trip — a lookup by path alone "
        "would have answered 'work', the first row it happened to reach")


def test_a_conversation_pinned_before_the_pairing_still_reads(conn):
    """Rows written before the pair was stored hold a bare list of strings."""
    conn.execute("INSERT INTO sessions (id, title, created_ms, updated_ms, "
                 "context_block, context_paths, context_ns, attribution) "
                 "VALUES ('old', 't', 1, 1, 'BLOCK', '[\"a.md\", \"b.md\"]', 'work', "
                 "'unverified')")
    conn.commit()

    got = contextpin_mod.pinned_context(conn, "old", "work")
    assert got is not None
    assert got[1] == [{"ns": "work", "path": "a.md"}, {"ns": "work", "path": "b.md"}]


def test_the_brain_lookup_by_path_alone_is_gone():
    """The helper that asked a `UNIQUE(ns, path)` table a path-only question."""
    assert not hasattr(run_mod, "_brain_of"), '_brain_of is back'


def test_a_resumed_run_continues_under_the_caps_it_was_given(conn):
    """The paused run's caps are stored on its row and were thrown away on resume."""
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
        " resumed_count, cap_max_tokens, cap_max_tool_calls, cap_max_wall_s) "
        "VALUES ('t-caps', 'q', 'work', 'hard', 'ollama', 1, 'failed', 0, "
        " 500000, 80, 1800)")
    replay_mod.checkpoint(conn, "t-caps", "messages",
                          [{"role": "user", "content": "q"}])
    conn.commit()

    plan = replay_mod.plan_resume(conn, "t-caps")
    assert plan.resumable
    assert (plan.cap_max_tokens, plan.cap_max_tool_calls, plan.cap_max_wall_s) == \
        (500000, 80, 1800.0), "the plan did not read the caps back off the run row"

    from core.inference import router as router_mod

    route = resume_mod._route_for_resume(plan, router_mod)
    assert route.caps.max_tokens == 500000
    assert route.caps.max_tool_calls == 80
    assert route.caps.max_wall_clock_s == 1800.0, 'the resumed route was rebuilt with Caps() — the unattended defaults'


def test_prior_usage_reads_tokens_calls_and_each_stopped_legs_own_clock(conn):
    """`core/agent/loop/replay.prior_usage`: what a resumed leg seeds its counters with."""
    from core.agent.loop import replay as replay_mod

    trace = "t-usage"
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?, 'q', 'work', 'hard', 'ollama', 1, 'needs_approval')", (trace,))
    hour = 3_600_000
    # Every column a real `Event` row always carries is given explicitly (never left as SQL NULL):
    # `SqliteEventSink.emit` writes the dataclass's own defaults — 0, not NULL — so a fixture that omitted one
    # would test a row shape production never produces.
    conn.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, tokens_in, tokens_out, cache_read, "
        "latency_ms, status) VALUES (?, 'a1', 'model_call', 1, 40, 10, 20, 0, 'ok')", (trace,))
    conn.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, tokens_in, tokens_out, cache_read, "
        "latency_ms, status) VALUES (?, 'a2', 'tool_call', 2, 0, 0, 0, 0, 'ok')", (trace,))
    conn.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, tokens_in, tokens_out, cache_read, "
        "latency_ms, status) VALUES (?, 'a3', 'model_call', 3, 0, 0, 0, 5000, "
        "'needs_approval')", (trace,))
    # Leg 2, an hour later, no cache this time.
    conn.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, tokens_in, tokens_out, cache_read, "
        "latency_ms, status) VALUES (?, 'b1', 'model_call', ?, 20, 5, 0, 0, 'ok')",
        (trace, 3 + hour))
    conn.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, tokens_in, tokens_out, cache_read, "
        "latency_ms, status) VALUES (?, 'b2', 'tool_call', ?, 0, 0, 0, 0, 'ok')",
        (trace, 4 + hour))
    conn.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, tokens_in, tokens_out, cache_read, "
        "latency_ms, status) VALUES (?, 'b3', 'model_call', ?, 0, 0, 0, 4000, "
        "'needs_approval')", (trace, 5 + hour))
    conn.commit()

    tokens, calls, wall_s = replay_mod.prior_usage(conn, trace)
    assert tokens == (40 + 20 + 10) + (20 + 0 + 5) == 95, 'cache_read must be added back onto tokens_in'
    assert calls == 2
    assert wall_s == 9.0, f"got {wall_s}s — only each stopped leg's own clock may count"


def test_prior_usage_is_zero_for_a_trace_with_no_events(conn):
    from core.agent.loop import replay as replay_mod

    assert replay_mod.prior_usage(conn, "no-such-trace") == (0, 0, 0.0)


def test_record_crash_terminal_gives_a_sigkilled_leg_its_own_wall(conn):
    """`core/agent/loop/replay.record_crash_terminal`."""
    from core.agent.loop import replay as replay_mod

    trace = "t-crash"
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?, 'q', 'work', 'hard', 'ollama', 1000, 'running')", (trace,))
    conn.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, tokens_in, tokens_out, "
        "cache_read, latency_ms, status) VALUES (?, 'a1', 'model_call', 5000, 10, 5, 0, 0, "
        "'ok')", (trace,))
    conn.commit()

    replay_mod.record_crash_terminal(conn, trace)
    tokens, calls, wall_s = replay_mod.prior_usage(conn, trace)
    assert wall_s == 4.0, f"expected the 4s gap from the run's start to its last event: {wall_s}"
    assert tokens == 15 and calls == 0, "the crash row must not also invent usage nobody made"


def test_record_crash_terminal_called_twice_does_not_double_the_wall(conn):
    """A DOUBLE CALL, NOT A DOUBLE ROW: the sweeps that call this only ever match a `running` row once."""
    from core.agent.loop import replay as replay_mod

    trace = "t-crash-twice"
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?, 'q', 'work', 'hard', 'ollama', 1000, 'running')", (trace,))
    conn.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, tokens_in, tokens_out, "
        "cache_read, latency_ms, status) VALUES (?, 'a1', 'model_call', 5000, 0, 0, 0, 0, "
        "'ok')", (trace,))
    conn.commit()

    replay_mod.record_crash_terminal(conn, trace)
    replay_mod.record_crash_terminal(conn, trace)

    rows = conn.execute(
        "SELECT COUNT(*) AS n FROM events WHERE trace_id = ? AND status = 'error'",
        (trace,)).fetchone()
    assert rows["n"] == 1, "calling the sweep's helper twice wrote a second row"
    assert replay_mod.prior_usage(conn, trace)[2] == 4.0


def test_record_crash_terminal_writes_nothing_for_a_leg_that_never_started(conn):
    """A leg the process killed before it wrote a single event has no gap to record."""
    from core.agent.loop import replay as replay_mod

    trace = "t-crash-nothing"
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?, 'q', 'work', 'hard', 'ollama', 1000, 'running')", (trace,))
    conn.commit()

    replay_mod.record_crash_terminal(conn, trace)

    rows = conn.execute(
        "SELECT COUNT(*) AS n FROM events WHERE trace_id = ?", (trace,)).fetchone()
    assert rows["n"] == 0
    assert replay_mod.prior_usage(conn, trace) == (0, 0, 0.0)


def test_prior_usage_raises_on_a_database_error_rather_than_seeding_zero(conn):
    """Reading a failed query as zero RESETS a resumed leg's caps instead of seeding them."""
    import sqlite3

    conn.execute("DROP TABLE events")
    conn.commit()

    with pytest.raises(sqlite3.Error):
        replay_mod.prior_usage(conn, "whatever")


def test_record_crash_terminal_raises_on_a_database_error(conn):
    """Same finding, the write side."""
    import sqlite3

    trace = "t-crash-db-error"
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?, 'q', 'work', 'hard', 'ollama', 1000, 'running')", (trace,))
    conn.commit()
    conn.execute("DROP TABLE events")
    conn.commit()

    with pytest.raises(sqlite3.Error):
        replay_mod.record_crash_terminal(conn, trace)


def test_claim_resume_stamps_a_zero_latency_marker_that_prior_usage_ignores(conn):
    """`claim_resume` stamps the resume MOMENT into `events` as a zero-latency `model_call` row, `status='resumed'`."""
    trace = "t-claim-resume"
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?, 'q', 'work', 'hard', 'ollama', 1000, 'needs_approval')", (trace,))
    conn.commit()

    plan = replay_mod.plan_resume(conn, trace)
    assert replay_mod.claim_resume(conn, plan)

    row = conn.execute(
        "SELECT kind, latency_ms, status FROM events WHERE trace_id = ?", (trace,)).fetchone()
    assert row is not None, "claim_resume wrote no marker row"
    assert (row["kind"], row["latency_ms"], row["status"]) == ("model_call", 0, "resumed")
    assert replay_mod.prior_usage(conn, trace) == (0, 0, 0.0), (
        "the marker's own zero latency must not be counted as wall clock")


def test_a_crash_after_a_resume_that_followed_a_long_pause_seeds_about_15s(conn):
    """Leg 1 runs 10s, is paused for approval for an hour, the owner approves and it resumes, leg 2 runs 5s."""
    trace = "t-crash-after-resume"
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?, 'q', 'work', 'hard', 'ollama', 0, 'running')", (trace,))
    # Leg 1: 10s of work, then the leg-ending row `AgentLoop._terminal` writes for the pause.
    conn.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, tokens_in, tokens_out, cache_read, "
        "latency_ms, status) VALUES (?, 'a1', 'model_call', 10000, 0, 0, 0, 10000, "
        "'needs_approval')", (trace,))
    # An hour passes — the owner is asleep — then the owner approves and the run resumes.
    hour = 3_600_000
    resume_ts = 10000 + hour
    conn.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, tokens_in, tokens_out, cache_read, "
        "latency_ms, status) VALUES (?, 'resume-1', 'model_call', ?, 0, 0, 0, 0, 'resumed')",
        (trace, resume_ts))
    # Leg 2: 5s of work, then SIGKILL — nothing closes this leg, which is what the sweep's
    # `record_crash_terminal` is for.
    conn.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, tokens_in, tokens_out, cache_read, "
        "latency_ms, status) VALUES (?, 'b1', 'model_call', ?, 0, 0, 0, 0, 'ok')",
        (trace, resume_ts + 5000))
    conn.commit()

    replay_mod.record_crash_terminal(conn, trace)

    _, _, wall_s = replay_mod.prior_usage(conn, trace)
    assert wall_s == 15.0, f"got {wall_s}s — the boundary must be the RESUME moment, not leg 1's own terminal event"


def test_a_run_that_predates_the_cap_columns_still_resumes(conn):
    """The fallback has to stay: a row with no caps recorded gets the defaults."""
    from core.inference import router as router_mod
    from core.types import Caps

    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
        " resumed_count, session_id) "
        "VALUES ('t-old', 'q', 'work', 'cheap', 'claude_cli', 1, 'failed', 0, 'sess-2')")
    conn.commit()

    route = resume_mod._route_for_resume(replay_mod.plan_resume(conn, "t-old"), router_mod)
    assert route.caps == Caps()


def test_a_rate_limited_turn_holding_a_tool_call_still_pauses(conn):
    """`park_if_paused` compared `status != "ok"`, and the cloud runner mints `ok:rate_limited`."""
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES ('t-rl', 'q', 'work', 'hard', 'claude_cli', 1, 'running')")
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, tool, input_digest, reason, requested_at) "
        "VALUES ('t-rl', 'toolu_1', 'Bash', 'digest', 'irreversible', 1)")
    conn.commit()

    for status in ("ok", "ok:rate_limited"):
        conn.execute("DELETE FROM checkpoints WHERE trace_id = 't-rl'")
        conn.execute("UPDATE approvals SET decided_at = NULL WHERE trace_id = 't-rl'")
        conn.commit()
        got, _output = run_mod.park_if_paused(conn, "t-rl", status, "the model's words")
        assert got == "needs_approval", f'a turn recorded as {status!r} with an undecided approval was not parked'


def test_a_run_with_nobody_to_ask_is_not_parked_on_the_way_out(conn):
    """THE LINE THAT DEFEATED THE CLOUD LANE'S OWN UNATTENDED POSTURE."""
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES ('t-alone', 'q', 'work', 'hard', 'claude_cli', 1, 'running')")
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, tool, input_digest, reason, requested_at) "
        "VALUES ('t-alone', 'toolu_3', 'Bash', 'digest', 'irreversible', 1)")
    conn.commit()

    got, output = run_mod.park_if_paused(conn, "t-alone", "ok", "what I managed",
                                         unattended=True)
    assert got == "ok", "a run nobody was watching was parked at a question nobody will see"
    assert output == "what I managed"

    # And the attended default is untouched, so the assertion above is about the flag
    # rather than about a function that stopped parking anything.
    again, _ = run_mod.park_if_paused(conn, "t-alone", "ok", "what I managed")
    assert again == "needs_approval"


def test_a_failed_turn_is_still_not_dressed_as_a_pause(conn):
    """The other direction, or `startswith` would turn every failure into a resumable tap
    that resumes straight back into the same failure."""
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES ('t-bad', 'q', 'work', 'hard', 'claude_cli', 1, 'running')")
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, tool, input_digest, reason, requested_at) "
        "VALUES ('t-bad', 'toolu_2', 'Bash', 'digest', 'irreversible', 1)")
    conn.commit()

    for status in ("failed", "budget_exceeded", "cancelled"):
        got, _out = run_mod.park_if_paused(conn, "t-bad", status, "")
        assert got == status


def test_the_constrained_column_sees_a_composite_status_too(conn):
    """The same `== "ok"` outlier, one file over."""
    import inspect

    from core.db import events as events_mod

    source = inspect.getsource(events_mod)
    assert 'if status.startswith("ok"):' in source, 'events.py compares status exactly again'
