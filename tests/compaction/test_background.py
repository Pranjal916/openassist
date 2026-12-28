"""The pass after an answer (`core.agent.loop.compacting`, `core.compaction.adapters.background`)."""

from __future__ import annotations

import json
import threading
import time

import pytest

from core.compaction.adapters import background as background_mod
from core.compaction.domain import checkpoint, numbers, units
from core.inference import model as model_mod
from core.agent.loop import compacting
from core.sessions import blocks as blocks_mod
from core.sessions import store as sessions_mod
from tests.doubles import fresh_db

FILLER = "and some more detail about the matter at hand " * 80
TOOLS = [{"type": "function", "function": {"name": "bash", "description": "run", "parameters": {"type": "object", "properties": {}}}}]


class _Model:
    """A `ModelClient` that answers a checkpoint (or raises) only once the test opens its gate, and says when it has been asked."""

    provider = "stub"

    def __init__(self, *, fails: bool = False):
        self.asked, self.gate, self.fails = threading.Event(), threading.Event(), fails

    def chat(self, messages, **kwargs):
        self.asked.set()
        assert self.gate.wait(10), "the test never let the model answer"
        if self.fails:
            raise RuntimeError("the summariser is down")
        return model_mod.ChatResult(text="## Objective\nthe owner's invoices\n## Done\n1. ran bash", model="stub-small", provider="stub", tokens_in=40, tokens_out=12)


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    conn = fresh_db(tmp_path / "openassist.db")
    yield tmp_path / "openassist.db", conn
    conn.close()


def _wired(monkeypatch, model: _Model) -> None:
    monkeypatch.setattr(model_mod, "client_for", lambda role="chat", **kw: model)
    monkeypatch.setattr(model_mod, "chat_model", lambda: ("stub", "stub-small"))


def _chat(conn, session_id: str, turns: int) -> str:
    """`turns` answered questions as the console and a run write them, the last with its run row and the `request` checkpoint its last call filed. Answers the last run's id."""
    trace = ""
    for i in range(turns):
        trace = f"{session_id[:8]}-{i}"
        asked = sessions_mod.append(conn, session_id, "user", f"remember CODEWORD-{i} {FILLER}")
        keeper = blocks_mod.Keeper(conn, session_id, trace, asked.id)
        keeper.add({"role": "user", "content": f"remember CODEWORD-{i} {FILLER}"})
        keeper.add({"role": "assistant", "content": "", "tool_calls": [{"id": f"call_{i}", "type": "function", "function": {"name": "bash", "arguments": json.dumps({"command": f"grep {i}"})}}]})
        keeper.add({"role": "tool", "tool_call_id": f"call_{i}", "name": "bash", "content": f"found CODEWORD-{i} {FILLER}"})
        keeper.add({"role": "assistant", "content": f"noted CODEWORD-{i} {FILLER}"})
        conn.execute("INSERT INTO runs (trace_id, conversation_id, anchor_message_id, started_ts, task, ns, tier, adapter, status, model) "
                     "VALUES (?, ?, ?, ?, 'x', 'memory', 'mid', 'ollama', 'ok', 'stub-small')", (trace, session_id, asked.id, i + 1))
        sessions_mod.append(conn, session_id, "assistant", f"noted CODEWORD-{i} {FILLER}", trace_id=trace, status="ok")
    conn.execute("INSERT INTO checkpoints (trace_id, seq, kind, payload, ts) VALUES (?, 1, 'request', ?, 1)",
                 (trace, json.dumps({"system": "THE SYSTEM MESSAGE", "tools": TOOLS, "think": None})))
    conn.commit()
    return trace


def _held(session_id: str) -> tuple[threading.Thread, dict]:
    """A turn of `session_id` held for the pass on a thread of its own, as a launch holds it: what it was told on its `compacting` frame, why the hold ended and when."""
    seen: dict = {"said": []}

    def turn() -> None:
        seen["why"] = compacting.hold(session_id, stopped=lambda: False, say=seen["said"].append)
        seen["at"] = time.monotonic()

    held = threading.Thread(target=turn)
    held.start()
    return held, seen


def _settled(session_id: str) -> None:
    deadline = time.monotonic() + 10
    while compacting.running(session_id) and time.monotonic() < deadline:
        time.sleep(0.02)
    assert not compacting.running(session_id), "the pass never ended"


def _path(conn, session_id: str) -> list:
    return [dict(row) for row in sessions_mod.head_path(conn, session_id)]


def test_a_message_sent_while_the_pass_runs_waits_only_for_the_rest_of_it_and_is_never_lost(db, monkeypatch):
    db_path, conn = db
    model = _Model()
    _wired(monkeypatch, model)
    session_id = sessions_mod.create(conn, title="long chat").id
    last = _chat(conn, session_id, 14)

    try:
        assert compacting.start(db_path, session_id, last) is True
        assert model.asked.wait(10), "a conversation past 90% of the trigger is summarised after the answer, unasked"
        assert compacting.start(db_path, session_id, last) is False, "one pass at a time per conversation"
        asked = sessions_mod.append(conn, session_id, "user", "and the next thing?")       # the owner's next message, written at once
        held, seen = _held(session_id)
        time.sleep(0.4)
        assert held.is_alive() and seen["said"] == [False], "the turn is held, saying 'Summarising earlier messages…'"
    finally:
        released = time.monotonic()
        model.gate.set()
    held.join(10)
    _settled(session_id)

    assert seen["why"] == compacting.ENDED and seen["said"] == [False, True]
    assert seen["at"] - released < 2.0, "held for the rest of the pass only, not for the cap"
    path = _path(conn, session_id)
    assert path[-1]["id"] == asked.id and path[-1]["content"] == "and the next thing?", "the message is where it was sent, last"
    assert path[-2]["kind"] == "compaction" and path[-3]["trace_id"] == last, "the divider sits after the answer the pass followed, in front of the message"
    replay = sessions_mod.history_without(conn, session_id, asked.id)
    seen_text = " ".join(str(m["content"]) for m in replay)
    assert seen_text.count(checkpoint.SUMMARY_OPEN) == 1 and "the owner's invoices" in seen_text, "the turn reads the checkpoint"
    assert "noted CODEWORD-13" in seen_text and "noted CODEWORD-2 " not in seen_text, "the newest turn whole, a middle one folded"
    record = json.loads(conn.execute("SELECT record FROM compaction_records WHERE trace_id = ?", (last,)).fetchone()[0])
    assert (record["caller"], record["outcome"]) == ("background", "summarised") and "summary" not in record
    run = conn.execute("SELECT source, status, conversation_id FROM runs WHERE source = 'compact'").fetchone()
    assert run is not None and run["status"] == "ok" and run["conversation_id"] is None, "a run of its own, never the conversation's live turn"


def test_a_pass_that_fails_leaves_the_fallback_checkpoint_and_one_too_slow_lets_the_message_go_without_overwriting_a_newer_one(db, monkeypatch):
    db_path, conn = db
    model = _Model(fails=True)
    _wired(monkeypatch, model)
    down = sessions_mod.create(conn, title="the summariser is down").id
    last = _chat(conn, down, 14)

    # THE SUMMARISER IS DOWN: the deterministic checkpoint is written in the background, and a message held for the pass goes the moment it ends.
    try:
        assert compacting.start(db_path, down, last) and model.asked.wait(10)
        held, seen = _held(down)
        time.sleep(0.2)
    finally:
        model.gate.set()
    held.join(10)
    _settled(down)
    assert seen["why"] == compacting.ENDED
    record = json.loads(conn.execute("SELECT record FROM compaction_records WHERE trace_id = ?", (last,)).fetchone()[0])
    assert record["outcome"] == "fallback" and "summariser failed" in record["fallback"]
    replay = " ".join(str(m["content"]) for m in sessions_mod.history_without(conn, down, None))
    assert replay.count(checkpoint.SUMMARY_OPEN) == 1 and "noted CODEWORD-2 " not in replay

    # TOO SLOW: a conversation at 95% of a trigger it still fits under. The message goes at the owner's cap; the turn's own pass writes a newer checkpoint; the late one is
    # dropped rather than written over it, and leaves no divider.
    slow = _Model()
    _wired(monkeypatch, slow)
    late = sessions_mod.create(conn, title="a slow summariser").id
    last = _chat(conn, late, 14)
    window = int(_size(conn, late) / 0.95 / numbers.TRIGGER_PERCENT * 100) + 2_048
    monkeypatch.setattr(background_mod, "trigger_window_for", lambda *a, **k: window)
    monkeypatch.setattr(compacting, "_cap", lambda: 0.3)
    try:
        assert compacting.start(db_path, late, last) and slow.asked.wait(10)
        asked = sessions_mod.append(conn, late, "user", "quick follow-up")
        held, seen = _held(late)
        held.join(5)
        assert seen["why"] == compacting.LATE and seen["said"] == [False, True], "the message goes on at the cap: the conversation fits without the checkpoint"
        blocks_mod.Keeper(conn, late, "t-turn", asked.id).snapshot([{"role": "user", "content": "THE TURN'S OWN CHECKPOINT"}, {"role": "user", "content": "quick follow-up"}])
    finally:
        slow.gate.set()
    _settled(late)
    replay = " ".join(str(m["content"]) for m in sessions_mod.history_without(conn, late, None))
    assert "THE TURN'S OWN CHECKPOINT" in replay and checkpoint.SUMMARY_OPEN not in replay, "the late checkpoint never overwrites a newer one"
    assert _path(conn, late)[-1]["content"] == "quick follow-up"
    assert conn.execute("SELECT COUNT(*) FROM messages WHERE session_id = ? AND kind = 'compaction'", (late,)).fetchone()[0] == 0, "a dropped pass leaves no divider"


def _size(conn, session_id: str) -> int:
    """The next request as the pass counts it: the system message, the replay and the tool schemas."""
    messages = [{"role": "system", "content": "THE SYSTEM MESSAGE"}, *(m for m, _ in sessions_mod.history_entries(conn, session_id))]
    return units.prompt_size(messages, held=units.schema_tokens(TOOLS))[0]
