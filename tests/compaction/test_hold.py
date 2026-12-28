"""A summary that came back no smaller is not asked for again on the next turn, only when the history has grown."""

from __future__ import annotations

import dataclasses
import json

from core.agent.turn import AgentLoop
from core.compaction.adapters import loop as compaction_loop
from core.compaction.domain import numbers
from core.inference import window as window_mod
from core.inference.model import ChatResult
from core.security import metered
from core.sessions import store as sessions_mod
from core.types import Caps, Context, Task
from core.util.stopped import OwnerStopped
from tests.agent.test_loop import ScriptedClient, brain, pytestmark  # noqa: F401 -- `brain` is a fixture; the host lane
from tests.compaction.fakes import round_, talk
from tests.doubles import asks_for_a_checkpoint

THREAD = [{"role": "system", "content": "s"}, *[{"role": "user" if i % 2 == 0 else "assistant", "content": f"line {i} " + "x" * 2_500} for i in range(40)]]
GROWN = [*THREAD, *[{"role": "assistant" if i % 2 else "user", "content": f"more {i} " + "y" * 10_000} for i in range(3)]]       # about 7.5k tokens more: past the rung-1 payoff


def _run(conn, session, trace: str, ts: int = 1) -> Context:
    conn.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, adapter, status) VALUES (?, ?, ?, 'x', 'memory', 'mid', 'ollama', 'running')", (trace, session.id, ts))
    conn.commit()
    return Context(trace_id=trace)


def _loop(conn, client, messages, monkeypatch):
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 32_768)
    loop = AgentLoop(conn, client=client, model="big")
    loop.messages = list(messages)
    return loop


def _records(conn, session):
    return [json.loads(r[0]) for r in conn.execute(
        "SELECT c.record FROM compaction_records c JOIN runs r ON r.trace_id = c.trace_id WHERE r.conversation_id = ? ORDER BY c.rowid", (session.id,))]


def test_a_pass_that_came_back_no_smaller_is_filed_on_the_conversation_and_the_next_turn_does_not_ask_again(brain, monkeypatch):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    client = ScriptedClient(summary="x" * 400_000)
    first = _loop(brain, client, THREAD, monkeypatch)
    ctx = _run(brain, session, "t-1")
    first._compacted(Task(prompt="x", ns="memory"), ctx, Caps(), tools=[])
    assert client.summarised == 1
    (held,) = _records(brain, session)
    assert held["outcome"] == "held" and held["hold"] > 0 and held["caller"] == "auto"
    assert not first.compactions and first._pending_compaction is None, "it changed nothing and rides no call: the receipt has no rebuild to count"

    # THE NEXT TURN: a new loop, the same conversation, the same history plus a short question.
    ctx2 = _run(brain, session, "t-2", ts=2)
    second = _loop(brain, client, [*THREAD, {"role": "user", "content": "and the next thing?"}], monkeypatch)
    second._seed_hold("t-2")
    second._compacted(Task(prompt="x", ns="memory"), ctx2, Caps(), tools=[])
    assert client.summarised == 1, "one short message does not make the same folded middle pay: no second call"

    third = _loop(brain, client, GROWN, monkeypatch)
    third._seed_hold("t-2")
    third._compacted(Task(prompt="x", ns="memory"), ctx2, Caps(), tools=[])
    assert client.summarised == 2, "the history grew by what a pass could pay for: it is tried again"


def test_a_pass_that_worked_after_it_ends_the_wait_for_the_turns_that_follow(brain, monkeypatch):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    client = ScriptedClient(summary="x" * 400_000)
    loop = _loop(brain, client, THREAD, monkeypatch)
    loop._compacted(Task(prompt="x", ns="memory"), _run(brain, session, "t-1"), Caps(), tools=[])
    brain.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, adapter, status) VALUES ('t-2', ?, 2, 'x', 'memory', 'mid', 'ollama', 'ok')", (session.id,))
    brain.execute("INSERT INTO compaction_records (span_id, trace_id, record) VALUES ('s2', 't-2', ?)", (json.dumps({"rung": "summary", "outcome": "summarised"}),))
    brain.commit()
    later = _loop(brain, client, THREAD, monkeypatch)
    later._seed_hold("t-3")
    assert later._hold == 0, "the newest record is a pass that rewrote the conversation, so the wait is over"


def test_the_hold_is_the_conversations_own_and_a_resumed_leg_of_the_same_run_finds_it(brain, monkeypatch):  # noqa: F811
    mine, other = sessions_mod.create(brain, title="a"), sessions_mod.create(brain, title="b")
    client = ScriptedClient(summary="x" * 400_000)
    loop = _loop(brain, client, THREAD, monkeypatch)
    loop._compacted(Task(prompt="x", ns="memory"), _run(brain, mine, "t-1"), Caps(), tools=[])
    held = loop._hold
    assert held > 0

    resumed = _loop(brain, client, THREAD, monkeypatch)
    resumed._seed_hold("t-1")                                                            # the same run, after an approval card: a new loop with nothing in memory
    assert resumed._hold == held

    elsewhere = _loop(brain, client, THREAD, monkeypatch)
    _run(brain, other, "t-9", ts=9)
    elsewhere._seed_hold("t-9")
    assert elsewhere._hold == 0, "another conversation's wait is not this one's"


def test_a_pass_that_asked_nobody_files_no_hold(brain, monkeypatch):  # noqa: F811
    """Nothing to fold costs nothing to repeat (`engine.Result.hold` is 0 then): there is nothing to wait for."""
    session = sessions_mod.create(brain, title="t")
    client = ScriptedClient()
    loop = _loop(brain, client, [{"role": "system", "content": "s"}, {"role": "user", "content": "x" * 120_000}], monkeypatch)
    loop._compacted(Task(prompt="x", ns="memory"), _run(brain, session, "t-1"), Caps(), tools=[])
    assert client.summarised == 0 and _records(brain, session) == []


def test_a_held_pass_is_not_one_of_the_two_that_stop_automatic_compaction(brain, monkeypatch):  # noqa: F811
    """Two summaries in a row that left the prompt above the line stop the automatic ones. A pass that changed nothing sits between them without breaking or making the count."""
    session = sessions_mod.create(brain, title="t")
    for n, outcome in enumerate(("ineffective", "held", "ineffective"), start=1):
        brain.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, adapter, status) VALUES (?, ?, ?, 'x', 'memory', 'mid', 'ollama', 'ok')", (f"old-{n}", session.id, n))
        brain.execute("INSERT INTO compaction_records (span_id, trace_id, record) VALUES (?, ?, ?)", (f"s{n}", f"old-{n}", json.dumps({"outcome": outcome})))
    _run(brain, session, "now", ts=9)
    loop = _loop(brain, ScriptedClient(), THREAD, monkeypatch)
    loop._seed_compaction_stop("now")
    assert loop._compaction_stopped is True


def test_a_record_that_does_not_read_or_names_no_wait_is_no_wait(brain):  # noqa: F811
    """What a store from another version, a crash mid-write or a hand edit leaves is read as no wait, never as an error that fails the turn."""
    from core.compaction.adapters import loop as compaction_loop

    session = sessions_mod.create(brain, title="t")
    for n, record in enumerate(("not json", json.dumps({"outcome": "held"}), json.dumps({"outcome": "held", "hold": "soon"}), json.dumps({"outcome": "held", "hold": True}),
                                json.dumps({"outcome": "held", "hold": -5}), json.dumps([1, 2]), json.dumps({"outcome": "held", "hold": 30_000})), start=1):
        brain.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, adapter, status) VALUES (?, ?, ?, 'x', 'memory', 'mid', 'ollama', 'ok')", (f"r-{n}", session.id, n))
        brain.execute("INSERT INTO compaction_records (span_id, trace_id, record) VALUES (?, ?, ?)", (f"s{n}", f"r-{n}", record))
        brain.commit()
        expected = 30_000 if n == 7 else 0
        assert compaction_loop.held_at(brain, session.id) == expected, record
    assert compaction_loop.held_at(brain, "") == 0 and compaction_loop.held_at(None, session.id) == 0


def test_a_store_that_will_not_take_the_wait_leaves_the_run_to_ask_once_more_and_does_not_fail_it(brain, monkeypatch):  # noqa: F811
    from core.compaction.adapters import loop as compaction_loop

    brain.execute("DROP TABLE compaction_records")
    brain.commit()
    compaction_loop.keep_hold(brain, "t-1", hold=30_000, caller="auto")          # no table: logged, never raised
    assert compaction_loop.held_at(brain, "anyone") == 0


class Looping(ScriptedClient):
    """A client whose checkpoint is the measured loop: the owner's requests numbered on and on, written through the stream callback as the SDK dialects do, until it stops them."""

    def chat(self, messages, **kwargs):
        if not asks_for_a_checkpoint(messages):
            return super().chat(messages, **kwargs)
        self.summarised += 1
        emit, said = metered.live_delta(), ""
        try:
            for n in range(10_000):
                piece = f"- Run these two commands, one call each, and tell me their exit codes: `echo checking {n}`, `test -d /workspace`.\n"
                emit("answer", piece)
                said += piece
        except OwnerStopped:
            said += piece
        return ChatResult(text=said, model="m", provider="ollama")


MIDDLE = [*talk(10, 3_000), *[m for n in range(3) for m in round_(n, 3_000)], *talk(20, 3_000)[1:]]       # past the trigger, with about 2.2k tokens for rung 1 to clear: under its payoff


def test_a_checkpoint_that_loops_is_stopped_thrown_away_and_the_wait_after_it_is_the_conversations_own(brain, monkeypatch):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    client = Looping()
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 32_768)
    loop = AgentLoop(brain, client=client, model="big")
    loop.messages = list(MIDDLE)
    spent = loop._compacted(Task(prompt="x", ns="memory"), _run(brain, session, "t-1"), Caps(), tools=[])

    (record,) = loop.compactions
    assert client.summarised == 1 and spent > 0, "the call was made, and it is the run's spend"
    assert (record.rung, record.outcome) == ("clear", "cleared") and "began to repeat" in record.fallback
    assert record.summariser["tokens_out"] < numbers.summary_cap(2_000), "stopped inside the cap: it did not run to the provider's limit"
    assert "echo checking" not in json.dumps(loop.messages), "the looped words are not in the conversation"
    assert loop._hold == record.hold > record.after, "the loop waits for the prompt to grow by what a pass could pay for"

    # THE RECORD RIDES ON THE NEXT MODEL CALL; the next turn's loop reads the wait from it, as from a `held` one.
    brain.execute("INSERT INTO compaction_records (span_id, trace_id, record) VALUES ('s1', 't-1', ?)", (json.dumps(dataclasses.asdict(record)),))
    brain.commit()
    _run(brain, session, "t-2", ts=2)
    second = AgentLoop(brain, client=client, model="big")
    second._seed_hold("t-2")
    assert second._hold == record.hold


def test_a_clear_that_carried_no_wait_ends_the_wait_a_clear_that_stood_in_keeps(brain):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    for n, record in enumerate((json.dumps({"outcome": "cleared", "hold": 30_000}), json.dumps({"outcome": "cleared"})), start=1):
        brain.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, adapter, status) VALUES (?, ?, ?, 'x', 'memory', 'mid', 'ollama', 'ok')", (f"c-{n}", session.id, n))
        brain.execute("INSERT INTO compaction_records (span_id, trace_id, record) VALUES (?, ?, ?)", (f"c{n}", f"c-{n}", record))
        brain.commit()
        assert compaction_loop.held_at(brain, session.id) == (30_000 if n == 1 else 0)


def test_a_model_that_always_loops_is_stopped_after_two_thrown_away_checkpoints_in_one_run(brain, monkeypatch):  # noqa: F811
    """Every pass of such a model is one full summary call that is thrown away, and the wait only slows the next: two in a row are as ineffective as two that did not help, and stop the automatic ones."""
    session = sessions_mod.create(brain, title="t")
    client = Looping()
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 32_768)
    loop = AgentLoop(brain, client=client, model="big")
    ctx = _run(brain, session, "t-1")
    loop.messages = list(MIDDLE)
    loop._compacted(Task(prompt="x", ns="memory"), ctx, Caps(), tools=[], caller="overflow")
    assert client.summarised == 1 and loop._ineffective == 1 and loop._compaction_stopped is False
    loop.messages = list(MIDDLE)
    loop._compacted(Task(prompt="x", ns="memory"), ctx, Caps(), tools=[], caller="overflow")
    assert client.summarised == 2 and loop._ineffective == 2 and loop._compaction_stopped is True


def test_a_thrown_away_checkpoint_that_left_no_record_is_counted_and_filed_as_cut(brain, monkeypatch):  # noqa: F811
    """With nothing for rung 1 to clear the pass changes nothing and files only its wait: the wait says it was cut, for the runs that follow."""
    session = sessions_mod.create(brain, title="t")
    client = Looping()
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 32_768)
    loop = AgentLoop(brain, client=client, model="big")
    loop.messages = [{"role": "system", "content": "s"}, *[{"role": "user" if i % 2 == 0 else "assistant", "content": f"line {i} " + "x" * 2_500} for i in range(40)]]
    loop._compacted(Task(prompt="x", ns="memory"), _run(brain, session, "t-1"), Caps(), tools=[])
    (held,) = _records(brain, session)
    assert held["outcome"] == "held" and held["cut"] == "repeating" and loop._ineffective == 1


def test_a_summary_that_came_back_no_smaller_is_not_a_cut_pass_and_files_no_cut(brain, monkeypatch):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    loop = _loop(brain, ScriptedClient(summary="x" * 400_000), THREAD, monkeypatch)
    loop._compacted(Task(prompt="x", ns="memory"), _run(brain, session, "t-1"), Caps(), tools=[])
    (held,) = _records(brain, session)
    assert held["outcome"] == "held" and "cut" not in held and loop._ineffective == 0


def _filed(conn, session, *records, start=1):
    for n, record in enumerate(records, start=start):
        conn.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, adapter, status) VALUES (?, ?, ?, 'x', 'memory', 'mid', 'ollama', 'ok')", (f"old-{n}", session.id, n))
        conn.execute("INSERT INTO compaction_records (span_id, trace_id, record) VALUES (?, ?, ?)", (f"s{n}", f"old-{n}", json.dumps(record)))
    conn.commit()


def _seeded(conn, session, monkeypatch) -> bool:
    _run(conn, session, f"now-{session.id}", ts=99)
    loop = _loop(conn, ScriptedClient(), THREAD, monkeypatch)
    loop._seed_compaction_stop(f"now-{session.id}")
    return loop._compaction_stopped


def test_the_next_run_starts_stopped_when_the_conversations_last_two_passes_were_cut_or_ineffective(brain, monkeypatch):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    _filed(brain, session, {"outcome": "held", "hold": 9_000, "cut": "repeating"}, {"outcome": "cleared", "hold": 9_000, "cut": "length"})
    assert _seeded(brain, session, monkeypatch) is True, "a wait that was a cut pass and a clear that stood in for one are two"
    other = sessions_mod.create(brain, title="u")
    _filed(brain, other, {"outcome": "ineffective"}, {"outcome": "held", "hold": 9_000, "cut": "length"}, start=10)
    assert _seeded(brain, other, monkeypatch) is True, "one of each kind is two as well"


def test_a_pass_that_worked_between_cut_ones_starts_the_count_again_and_a_plain_wait_is_neither(brain, monkeypatch):  # noqa: F811
    worked = sessions_mod.create(brain, title="t")
    _filed(brain, worked, {"outcome": "cleared", "cut": "length", "hold": 9_000}, {"outcome": "summarised"}, {"outcome": "held", "hold": 9_000, "cut": "repeating"})
    assert _seeded(brain, worked, monkeypatch) is False, "the newest cut one has a summary that worked before it"
    waited = sessions_mod.create(brain, title="u")
    _filed(brain, waited, {"outcome": "held", "hold": 9_000, "cut": "length"}, {"outcome": "held", "hold": 9_000}, {"outcome": "cleared", "cut": "repeating", "hold": 9_000}, start=10)
    assert _seeded(brain, waited, monkeypatch) is True, "a wait that was no cut sits between two cut passes and is neither"
    alone = sessions_mod.create(brain, title="v")
    _filed(brain, alone, {"outcome": "held", "hold": 9_000, "cut": "length"}, start=20)
    assert _seeded(brain, alone, monkeypatch) is False, "one is not two"


def test_a_record_that_names_a_cut_without_saying_what_is_still_read_and_a_wrong_shape_stops_nothing(brain, monkeypatch):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    _filed(brain, session, {"outcome": "cleared", "cut": ""}, [1, 2], "not a record")
    assert _seeded(brain, session, monkeypatch) is False


def _guard_says(loop, monkeypatch) -> str:
    """What the window guard tells the owner of a conversation too long for the window, with the loop as it stands."""
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 8_192)
    loop.messages = [{"role": "system", "content": "s"}, {"role": "user", "content": "x" * 90_000}]
    return loop._cannot_fit([])


def _seeded_loop(conn, session, monkeypatch, *records):
    _filed(conn, session, *records, start=50)
    _run(conn, session, f"now-{session.id}", ts=99)
    loop = _loop(conn, ScriptedClient(), THREAD, monkeypatch)
    loop._seed_compaction_stop(f"now-{session.id}")
    assert loop._compaction_stopped is True
    return loop


def test_two_summaries_that_came_back_no_smaller_are_said_as_that(brain, monkeypatch):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    loop = _seeded_loop(brain, session, monkeypatch, {"outcome": "ineffective"}, {"outcome": "ineffective"})
    assert window_mod.COMPACTION_STOPPED in _guard_says(loop, monkeypatch)


def test_two_thrown_away_checkpoints_are_said_as_that_and_not_as_no_room_when_a_clear_freed_a_lot(brain, monkeypatch):  # noqa: F811
    """A thrown-away checkpoint counts toward the stop even when the clear that stood in for it freed a lot, so "did not make room" would be untrue of it: the line says what happened."""
    session = sessions_mod.create(brain, title="t")
    loop = _seeded_loop(brain, session, monkeypatch, {"outcome": "cleared", "freed": 40_000, "hold": 9_000, "cut": "length"}, {"outcome": "held", "hold": 9_000, "cut": "repeating"})
    said = _guard_says(loop, monkeypatch)
    assert window_mod.COMPACTION_STOPPED_CUT in said
    assert "did not make room" not in said and "thrown away" in said


def test_one_of_each_is_said_as_two_that_did_not_help(brain, monkeypatch):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    loop = _seeded_loop(brain, session, monkeypatch, {"outcome": "ineffective"}, {"outcome": "held", "hold": 9_000, "cut": "length"})
    said = _guard_says(loop, monkeypatch)
    assert window_mod.COMPACTION_STOPPED_MIXED in said and "did not make room" not in said


def test_the_reason_is_the_runs_own_when_the_passes_were_cut_in_this_run(brain, monkeypatch):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    client = Looping()
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 32_768)
    loop = AgentLoop(brain, client=client, model="big")
    ctx = _run(brain, session, "t-1")
    for _ in range(2):
        loop.messages = list(MIDDLE)
        loop._compacted(Task(prompt="x", ns="memory"), ctx, Caps(), tools=[], caller="overflow")
    assert loop._compaction_stopped is True
    assert window_mod.COMPACTION_STOPPED_CUT in _guard_says(loop, monkeypatch)


def test_a_pass_that_helped_starts_the_reason_again(brain, monkeypatch):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    loop = _seeded_loop(brain, session, monkeypatch, {"outcome": "ineffective"}, {"outcome": "held", "hold": 9_000, "cut": "length"})
    loop._count_pass(ineffective=False)
    assert loop._compaction_stopped is False and loop._cut_passes == 0
    loop._count_pass(ineffective=True, cut=True)
    loop._count_pass(ineffective=True)
    assert loop._compaction_stopped is True and window_mod.COMPACTION_STOPPED_MIXED in _guard_says(loop, monkeypatch)
