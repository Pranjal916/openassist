"""Durable execution and context compaction (DESIGN C5)."""

from __future__ import annotations

import pytest

from core.compaction.app import engine
from core.compaction.domain import units
from core.compaction.domain.checkpoint import SUMMARY_OPEN
from core.compaction.ports import Reply
from core.agent.loop import replay
from tests.doubles import fresh_db
from core.db.events import SqliteEventSink
from core.inference.model import ModelUnavailable
from core.types import Caps, now_ms


@pytest.fixture
def db(tmp_path):
    conn = fresh_db(tmp_path / "d.db")
    return conn


def start(conn, trace_id, *, adapter="ollama", status="running", session_id=None):
    sink = SqliteEventSink(conn)
    sink.start_run(trace_id, "do a thing", "health", "cheap", adapter, Caps(), now_ms())
    conn.execute("UPDATE runs SET status = ?, session_id = ? WHERE trace_id = ?",
                 (status, session_id, trace_id))
    conn.commit()
    return sink


def pause_on(conn, trace_id, span_id="c1", *, tool="write_note", decision=None):
    """A run parked on an irreversible call, with the approvals row that pause creates.

    Both halves matter and they are separate rows. The CHECKPOINT records what the model
    wanted to do; the APPROVALS row is where a human's answer goes. `decision=None` is the
    3am state — asked, nobody awake, nothing decided.
    """
    replay.checkpoint(conn, trace_id, "pending_approval", {"tool": tool, "span_id": span_id})
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest, decision, decided_at, decided_by) "
        "VALUES (?, ?, 'health', ?, 'irreversible-needs-approval', 'irreversible', ?, "
        "'the actual command', ?, ?, ?)",
        (trace_id, span_id, tool, now_ms(), decision,
         now_ms() if decision else None, "owner" if decision else None),
    )
    conn.commit()


def test_a_checkpoint_round_trips(db):
    start(db, "t1")
    replay.checkpoint(db, "t1", "messages", [{"role": "user", "content": "hi"}])
    assert replay.last_checkpoint(db, "t1", "messages") == [{"role": "user", "content": "hi"}]


def test_the_latest_checkpoint_wins(db):
    start(db, "t1")
    for i in range(3):
        replay.checkpoint(db, "t1", "messages", [{"role": "user", "content": f"turn {i}"}])
    assert replay.last_checkpoint(db, "t1", "messages")[0]["content"] == "turn 2"
    assert len(replay.history(db, "t1")) == 3


def test_sequence_numbers_are_allocated_inside_the_write(db):
    """Read-then-write on `seq` would collide under concurrency; it is one statement inside one transaction instead."""
    start(db, "t1")
    seqs = [replay.checkpoint(db, "t1", "messages", [i]) for i in range(5)]
    assert seqs == [1, 2, 3, 4, 5]


def test_checkpoints_of_different_runs_do_not_interleave(db):
    start(db, "t1")
    start(db, "t2")
    replay.checkpoint(db, "t1", "messages", ["a"])
    replay.checkpoint(db, "t2", "messages", ["b"])
    assert replay.last_checkpoint(db, "t1", "messages") == ["a"]
    assert replay.last_checkpoint(db, "t2", "messages") == ["b"]


def test_a_local_run_resumes_from_its_own_messages(db):
    """The happy path — and note what makes it happy: an APPROVED approvals row."""
    start(db, "t1", adapter="ollama", status="needs_approval")
    replay.checkpoint(db, "t1", "messages", [{"role": "user", "content": "hi"}])
    pause_on(db, "t1", decision="approved")

    plan = replay.plan_resume(db, "t1")
    assert plan.kind == "local" and plan.resumable
    assert plan.messages == [{"role": "user", "content": "hi"}]
    assert plan.pending_approval["tool"] == "write_note"


def test_a_run_paused_on_an_undecided_action_is_not_resumable(db):
    """The 3am rule, at the layer that was breaking it."""
    start(db, "t1", adapter="ollama", status="needs_approval")
    replay.checkpoint(db, "t1", "messages", [{"role": "user", "content": "hi"}])
    pause_on(db, "t1", decision=None)

    plan = replay.plan_resume(db, "t1")
    assert not plan.resumable
    assert "has not decided" in plan.reason
    assert plan.pending_approval is None, 'an undecided call must not travel on the plan at all'


def test_a_denied_action_does_not_come_back_as_a_resume(db):
    """Denied means it does not happen. Resuming as though it had is worse than stopping."""
    start(db, "t1", adapter="ollama", status="needs_approval")
    replay.checkpoint(db, "t1", "messages", [{"role": "user", "content": "hi"}])
    pause_on(db, "t1", decision="denied")

    plan = replay.plan_resume(db, "t1")
    assert not plan.resumable and "denied" in plan.reason


def test_an_approval_for_a_different_span_does_not_authorise_this_one(db):
    """Approvals are matched on the span, not on the run."""
    start(db, "t1", adapter="ollama", status="needs_approval")
    replay.checkpoint(db, "t1", "messages", [{"role": "user", "content": "hi"}])
    # Decided — but about a different call.
    pause_on(db, "t1", span_id="some-other-span", tool="read_note", decision="approved")
    replay.checkpoint(db, "t1", "pending_approval", {"tool": "rm", "span_id": "the-real-one"})

    plan = replay.plan_resume(db, "t1")
    assert not plan.resumable, 'a decision about one call authorised a different one'


def test_a_stored_session_id_is_not_a_way_back_in(db):
    """It lived inside the seat's own CLI store, which was the only copy of it."""
    start(db, "t2", adapter="claude_code", status="budget_exceeded", session_id="sess-9")
    plan = replay.plan_resume(db, "t2")
    assert not plan.resumable
    assert "no checkpoint" in plan.reason


def test_a_completed_run_is_not_resumable(db):
    start(db, "t3", status="ok")
    plan = replay.plan_resume(db, "t3")
    assert not plan.resumable and "already completed" in plan.reason


def test_a_run_with_neither_checkpoint_nor_session_says_why(db):
    start(db, "t4", adapter="ollama", status="error")
    plan = replay.plan_resume(db, "t4")
    assert not plan.resumable
    assert "no checkpoint" in plan.reason


def test_an_unknown_run_is_not_a_crash(db):
    assert replay.plan_resume(db, "nope").kind == "none"


def test_resuming_is_counted(db):
    start(db, "t5", status="needs_approval")
    replay.checkpoint(db, "t5", "messages", [{"role": "user", "content": "x"}])
    assert replay.claim_resume(db, replay.plan_resume(db, "t5"))
    SqliteEventSink(db).finish_run("t5", "needs_approval", now_ms(), "Paused.")
    assert replay.claim_resume(db, replay.plan_resume(db, "t5"))
    assert replay.plan_resume(db, "t5").resumed_count == 2


# THE ENGINE ALONE (`core.compaction.app.engine.run`), with a summariser that answers a fixed checkpoint: what
# a pass keeps, when it fires and what it refuses to do.

#: A window of 5,000 with the shipped 2,048-token answer reserve puts the trigger at 2,214 tokens; the conversations below are about 4,000.
WINDOW, RESERVE = 5_000, 2_048


class Summariser:
    """The engine's `Summariser` (`core.compaction.ports`): one fixed checkpoint, and a count of the times it was asked."""

    window = None
    thinking = 0

    def __init__(self, text="Established: A, B and C. Still to do: D."):
        self.text = text
        self.calls = 0

    def summarise(self, messages, *, target, cap):
        self.calls += 1
        return Reply(text=self.text, model="m", tokens_in=800, tokens_out=40)


def conversation(n: int, size: int = 400) -> list[dict]:
    messages = [{"role": "system", "content": "You are a careful assistant."}]
    for i in range(n):
        messages.append({"role": "user", "content": f"question {i} " + "x" * size})
        messages.append({"role": "assistant", "content": f"answer {i} " + "y" * size})
    return messages


def run(messages, summariser, *, window: int | None = WINDOW, caller: str = "auto"):
    return engine.run(engine.Request(messages=messages, window=window, reserve=RESERVE, caller=caller), summariser)


def test_a_short_conversation_is_left_alone(db):
    messages = conversation(2)
    summariser = Summariser()
    result = run(messages, summariser, window=100_000)
    assert result.messages == messages and result.record is None and summariser.calls == 0


def test_a_long_conversation_is_compacted_and_stays_usable(db):
    messages = conversation(20)
    summariser = Summariser()
    result = run(messages, summariser)
    out = result.messages

    assert summariser.calls == 1 and result.record.rung == "summary" and result.record.outcome == "summarised"
    assert len(out) < len(messages)
    assert out[0]["role"] == "system", "dropping the instructions would change behaviour"
    # FOUND, NOT INDEXED: the owner's own rows stand between the checkpoint and the tail.
    summary = next(str(m.get("content") or "") for m in out if str(m.get("content") or "").startswith(SUMMARY_OPEN))
    assert "Established: A, B and C" in summary
    assert out[-1] == messages[-1], "the most recent turn must survive verbatim"
    assert units.estimate_tokens(out) < units.estimate_tokens(messages)


@pytest.mark.parametrize("window", [4_200, 4_600, 5_000, 5_400, 5_800])
def test_a_tool_result_is_never_orphaned_from_its_call(db, window):
    """A `role: tool` message whose assistant `tool_calls` turn was summarised away is a conversation the
    provider rejects as malformed — a compaction that breaks the run is worse than no compaction."""
    messages = conversation(10)
    for n in range(3):
        messages.append({"role": "assistant", "content": "", "tool_calls": [
            {"id": f"c{n}a", "type": "function", "function": {"name": "bash", "arguments": "{}"}},
            {"id": f"c{n}b", "type": "function", "function": {"name": "bash", "arguments": "{}"}}]})
        messages += [{"role": "tool", "tool_call_id": f"c{n}a", "name": "bash", "content": f"result {n}a " + "z" * 500},
                     {"role": "tool", "tool_call_id": f"c{n}b", "name": "bash", "content": f"result {n}b " + "z" * 500}]
    messages += conversation(3)[1:]

    result = run(messages, Summariser(), window=window)

    assert result.record is not None, "the pass did not fire, so this proves nothing"
    assert units.unpaired(result.messages) == set()


def test_an_unreachable_summariser_still_returns_a_usable_conversation(db):
    """Losing detail beats losing the run."""

    class Dead(Summariser):
        def summarise(self, messages, *, target, cap):
            raise ModelUnavailable("down")

    messages = conversation(20)
    result = run(messages, Dead())
    out = result.messages
    assert result.record.outcome == "fallback" and "ModelUnavailable" in result.record.fallback
    assert len(out) < len(messages)
    summary = next(str(m.get("content") or "") for m in out if str(m.get("content") or "").startswith(SUMMARY_OPEN))
    assert summary.strip() != SUMMARY_OPEN, "the checkpoint written with no model says nothing"
    assert out[0]["role"] == "system"


def test_compaction_triggers_before_the_wall_not_at_it(db):
    """Fires at 75% of the room the request has once the reply is reserved."""
    messages = conversation(20)
    total = units.estimate_tokens(messages)

    def fires(window: int) -> bool:
        return run(messages, Summariser(), window=window).record is not None

    # Occupying 80% of the room: compact now, while there is still room to do it.
    assert fires(int(total / 0.80) + RESERVE)
    # Occupying 50%: plenty of headroom, leave it alone.
    assert not fires(int(total / 0.50) + RESERVE)
    assert not fires(total * 10)


def test_a_summary_that_does_not_shrink_is_not_a_compaction(db):
    """EFF-1's second half."""
    messages = conversation(20)
    result = run(messages, Summariser(text="w" * 200_000))

    assert result.messages == messages and result.record is None and result.reason == "not smaller", "a non-shrinking summary was accepted"


def test_the_shrink_guard_does_not_block_a_real_compaction(db):
    """The guard above must not be so eager it refuses every compaction."""
    out = run(conversation(20), Summariser()).messages
    assert units.estimate_tokens(out) < units.estimate_tokens(conversation(20))
