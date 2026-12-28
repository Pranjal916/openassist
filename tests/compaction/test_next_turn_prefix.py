"""The request after a summary pass and the next turn's request, rebuilt from the stored rows, are the same bytes."""

from __future__ import annotations

import json

import pytest

from core.agent import prompt as loopprompt
from core.agent.turn import AgentLoop
from core.compaction.domain import checkpoint
from core.inference import sdk_anthropic, sdk_openai
from core.agent.loop import threadorigin
from core.security import capability as capability_mod
from core.security import provenance
from core.security import turn as turn_mod
from core.sessions import blocks as blocks_mod
from core.sessions import store as sessions_mod
from core.types import Caps, Context, Task
from tests.agent.test_loop import ScriptedClient, brain, pytestmark as host_lane  # noqa: F401 -- `brain` is a fixture
from tests.compaction.fakes import SYSTEM
from tests.security.test_thread_provenance import _owner_row, conn, sentinel  # noqa: F401 -- fixtures

pytestmark = [pytest.mark.slow, host_lane]

FILLER = "q" * 3_000


def _wire(messages: list[dict]) -> list[list[dict]]:
    """The messages as each dialect sends them, JSON as it goes on the road."""
    kw = {"temperature": 0.0, "max_tokens": 100, "tools": None, "off": None}
    return [sdk_openai.request("ollama-local", "m", messages, **kw)["messages"], sdk_anthropic.request("anthropic", "claude", messages, **kw)["messages"]]


def _begin(conn, session, n: int):
    trace = f"t-{n}"
    asked = _owner_row(conn, session, f"question {n} {FILLER}", trace=trace)
    origin = provenance.parse(conn.execute("SELECT origin FROM messages WHERE id = ?", (asked.id,)).fetchone()["origin"])
    conn.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, adapter, status) VALUES (?, ?, ?, 'x', 'memory', 'mid', 'ollama', 'running')", (trace, session.id, n))
    conn.commit()
    return trace, asked, turn_mod.begin_turn(trace, session_id=session.id, owner_text=asked.content), origin


def _turn(conn, session, n: int, *, summarise: bool, monkeypatch) -> tuple[AgentLoop, Context]:
    """One run of the conversation as the loop makes it: the replay it is handed, the question, a pass when asked, and the answer, every message filed in the transcript."""
    trace, asked, cap, origin = _begin(conn, session, n)
    ctx = Context(trace_id=trace, system_prompt=SYSTEM["content"])
    task = Task(prompt=asked.content, ns="memory", origin={**origin})
    loop = AgentLoop(conn, client=ScriptedClient(), model="big")
    loop.transcript = blocks_mod.Keeper(conn, session.id, trace, asked.id)
    loop.client.provider = "ollama-local"
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 8_192)
    with capability_mod.use(cap):
        loop.prior = threadorigin.admit(sessions_mod.history_without(conn, session.id, asked.id, starting=trace), session.id)
        loop.messages = loop._initial_messages(task, ctx)
        loop._trace_id = trace
        for message in loop.messages[1 + len(loop.prior):]:
            loop.transcript.add(message)
        if summarise:
            loop._compacted(task, ctx, Caps(), tools=[], caller="overflow")
            assert [r.rung for r in loop.compactions] == ["summary"], "the pass this test is about did not happen"
        loop._append({"role": "assistant", "content": f"answer {n} {FILLER}"})
    sessions_mod.append(conn, session.id, "assistant", f"answer {n} {FILLER}", trace_id=trace, status="ok")
    return loop, ctx


def _next_turn(conn, session, n: int, ctx: Context) -> list[dict]:
    """The messages the next turn's first call is handed: the replay of the stored rows, then its question."""
    trace, asked, cap, origin = _begin(conn, session, n)
    task = Task(prompt=asked.content, ns="memory", origin={**origin})
    with capability_mod.use(cap):
        prior = threadorigin.admit(sessions_mod.history_without(conn, session.id, asked.id, starting=trace), session.id)
        return loopprompt.initial_messages(task, ctx, skills=loopprompt.skills_block(conn, "memory"), prior=prior)


def test_the_next_turn_opens_with_the_bytes_the_pass_s_own_run_last_sent(sentinel, conn, monkeypatch):  # noqa: F811
    session = sessions_mod.create(conn, title="t")
    for n in range(1, 5):
        _turn(conn, session, n, summarise=False, monkeypatch=monkeypatch)
    run, ctx = _turn(conn, session, 5, summarise=True, monkeypatch=monkeypatch)
    assert any(checkpoint.is_summary(m) for m in run.messages) and any(note in str(m.get("content")) for m in run.messages for note in (threadorigin.messages_mod.SUMMARY_NOTE, threadorigin.messages_mod.SUMMARY_NOTE_VOUCHED)), \
        "the checkpoint the run carries on with is handed over as data, as a replay hands it"

    after = _next_turn(conn, session, 6, ctx)
    for sent, replayed in zip(_wire(run.messages), _wire(after), strict=True):
        was, now = json.dumps(sent), json.dumps(replayed)
        assert now.startswith(was[:-1]), f"the next turn does not begin with the last request of the run that made the pass:\n{_first_difference(was, now)}"


def test_a_conversation_with_no_sentinel_is_the_same_bytes_too(conn, monkeypatch):  # noqa: F811
    from tests.doubles import fresh_db  # noqa: F401 -- `conn` is the plain database here

    session = sessions_mod.create(conn, title="t")
    plain = _plain(conn, session, monkeypatch)
    after = _next_turn_plain(conn, session, plain[1])
    for sent, replayed in zip(_wire(plain[0].messages), _wire(after), strict=True):
        assert json.dumps(replayed).startswith(json.dumps(sent)[:-1])


def _first_difference(was: str, now: str) -> str:
    at = next((i for i, (a, b) in enumerate(zip(was, now, strict=False)) if a != b), min(len(was), len(now)))
    return f"first differing byte {at}: ...{was[max(at - 60, 0):at + 80]!r} against ...{now[max(at - 60, 0):at + 80]!r}"


def _plain(conn, session, monkeypatch):
    """No sentinel: nothing carries an origin, and a replay fences nothing."""
    for n in range(1, 5):
        sessions_mod.append(conn, session.id, "user", f"question {n} {FILLER}")
        sessions_mod.append(conn, session.id, "assistant", f"answer {n} {FILLER}", trace_id=f"p-{n}", status="ok")
    asked = sessions_mod.append(conn, session.id, "user", f"question 5 {FILLER}")
    trace = "p-5"
    conn.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, adapter, status) VALUES (?, ?, 5, 'x', 'memory', 'mid', 'ollama', 'running')", (trace, session.id))
    conn.commit()
    ctx = Context(trace_id=trace, system_prompt=SYSTEM["content"])
    task = Task(prompt=asked.content, ns="memory")
    loop = AgentLoop(conn, client=ScriptedClient(), model="big")
    loop.transcript = blocks_mod.Keeper(conn, session.id, trace, asked.id)
    loop.client.provider = "ollama-local"
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 8_192)
    loop.prior = threadorigin.admit(sessions_mod.history_without(conn, session.id, asked.id, starting=trace), session.id)
    loop.messages = loop._initial_messages(task, ctx)
    loop._trace_id = trace
    for message in loop.messages[1 + len(loop.prior):]:
        loop.transcript.add(message)
    loop._compacted(task, ctx, Caps(), tools=[], caller="overflow")
    assert [r.rung for r in loop.compactions] == ["summary"]
    loop._append({"role": "assistant", "content": f"answer 5 {FILLER}"})
    sessions_mod.append(conn, session.id, "assistant", f"answer 5 {FILLER}", trace_id=trace, status="ok")
    return loop, ctx


def _next_turn_plain(conn, session, ctx: Context) -> list[dict]:
    asked = sessions_mod.append(conn, session.id, "user", "question 6")
    prior = threadorigin.admit(sessions_mod.history_without(conn, session.id, asked.id, starting="p-6"), session.id)
    return loopprompt.initial_messages(Task(prompt=asked.content, ns="memory"), ctx, skills=loopprompt.skills_block(conn, "memory"), prior=prior)
