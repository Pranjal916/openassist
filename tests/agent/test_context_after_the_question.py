"""What the system looked up for a turn (the notes a search found, the background tasks going) is handed over as the result of a call it made, after the question."""

from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

import pytest

from core.agent import prompt as prompt_mod
from core.config import fence
from core.db.events import SqliteEventSink
from core.agent.loop import runbus as runbus_mod
from core.agent.loop.executors import _owned_loop
from core.agent.loop.outcome import RunRequest
from core.sessions import blocks as blocks_mod
from core.sessions import store as sessions_mod
from core.types import Caps, Context, Task, now_ms
from tests.agent.test_loop import ScriptedClient, allow_all, brain, turn  # noqa: F401

pytestmark = pytest.mark.usefixtures("host_lane")

NOTES = '<note path="areas/home.md">\n- The library card renews on the first of March — you, chat, 2000-01-01\n</note>'


def _ctx(trace="t-1"):
    return Context(trace_id=trace, system_prompt="You are the assistant.")


def test_the_notes_are_the_result_of_a_call_after_the_question_and_never_part_of_it():
    task = Task(prompt="when does the library card renew?", context=NOTES)

    messages = prompt_mod.initial_messages(task, _ctx("run 1/x"), prior=({"role": "user", "content": "hello"}, {"role": "assistant", "content": "hi"}))

    assert [m["role"] for m in messages] == ["system", "user", "assistant", "user", "assistant", "tool"]
    assert messages[3]["content"] == "when does the library card renew?", "the owner's message holds their words and nothing a note said"
    call, result = messages[4]["tool_calls"][0], messages[5]
    assert call["function"]["name"] == prompt_mod.CONTEXT_CALL and result["name"] == prompt_mod.CONTEXT_CALL
    assert result["tool_call_id"] == call["id"] == "context-run1x", "the result answers the call, and the id is the run's own"
    assert NOTES in result["content"] and "trust=\"untrusted\"" in result["content"], "what the system looked up is data, fenced"


def test_the_question_carries_where_its_words_came_from_and_the_origin_is_not_a_part_of_them():
    origin = {"kind": "owner", "source": "chat", "receipt": "ab" * 32, "trace": "t-1", "seq": 3}

    question = prompt_mod.initial_messages(Task(prompt="hello", origin=origin), _ctx(), prior=())[-1]

    assert question["origin"] == origin and question["content"] == "hello"


def test_the_transcript_keeps_the_question_the_call_and_its_result_and_replays_them_whole(brain, monkeypatch):  # noqa: F811
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    session = sessions_mod.create(brain, title="t")
    asked = sessions_mod.append(brain, session.id, "user", "when does the library card renew?")
    trace = "t-1"
    request = RunRequest(text=asked.content, history_of=session.id, asked_id=asked.id, source="chat")
    runbus_mod.queue_run(brain, request, trace, conversation_id=session.id, anchor_message_id=asked.id)
    SqliteEventSink(brain).start_run(trace, asked.content, "memory", "cheap", "ollama", Caps(), now_ms())
    client = ScriptedClient(turn("On the first of March."))
    route = SimpleNamespace(model="qwen2.5:7b-instruct", caps=Caps())

    asyncio.run(_owned_loop(Task(prompt=asked.content, ns="memory", context=NOTES), route, _ctx(trace), SqliteEventSink(brain), conn=brain, client=client, prior=()))
    sessions_mod.append_answer(brain, session.id, "On the first of March.", trace_id=trace, status="ok")

    assert [m["role"] for m in client.seen[0]] == ["system", "user", "assistant", "tool"]
    kept = [blocks_mod.to_message(json.loads(r["block"])) for r in brain.execute("SELECT block FROM run_blocks WHERE session_id = ? ORDER BY seq", (session.id,))]
    assert [m["role"] for m in kept] == ["user", "assistant", "tool", "assistant"]
    assert NOTES in kept[2]["content"]
    asking = sessions_mod.append(brain, session.id, "user", "and the librarian?")
    replay = sessions_mod.history_without(brain, session.id, asking.id)
    assert [m["role"] for m in replay] == ["user", "assistant", "tool", "assistant"] and NOTES in replay[2]["content"]


# --------------------------------------------------------------------------- each dialect writes the pair its own provider accepts


def _loop_after_the_question():
    """The question, the system's call and its result, then a real tool call the model made and its result, then the model's answer."""
    with fence.use("conv-1"):           # a session in scope, as in a run: the mark is the session's, so the bytes of a replay are the same
        messages = prompt_mod.initial_messages(Task(prompt="when does the library card renew?", context=NOTES), _ctx("t-9"), prior=())
    return [*messages,
            {"role": "assistant", "content": "", "tool_calls": [{"id": "call-1", "type": "function", "function": {"name": "memory_search", "arguments": "{\"query\": \"library card\"}"}}]},
            {"role": "tool", "tool_call_id": "call-1", "name": "memory_search", "content": "[Source 1] the library card renews on the first of March"},
            {"role": "assistant", "content": "On the first of March."}]


def test_the_anthropic_dialect_hands_it_over_as_a_fenced_text_part_after_the_question_and_seeds_no_tool_use():
    """A seeded `tool_use` that no thinking block opens is refused on a model that thinks, and it would be the last assistant turn of the loop."""
    from core.inference import sdk_anthropic

    turns = sdk_anthropic.turns(_loop_after_the_question(), "claude-sonnet-5-5")

    assert [t["role"] for t in turns] == ["user", "assistant", "user", "assistant"], turns
    question = turns[0]["content"]
    assert [p["type"] for p in question] == ["text", "text"] and question[0]["text"] == "when does the library card renew?"
    assert NOTES in question[1]["text"] and "trust=\"untrusted\"" in question[1]["text"]
    used = [b for t in turns for b in (t["content"] if isinstance(t["content"], list) else []) if b.get("type") in ("tool_use", "tool_result")]
    assert [(b["type"], b.get("name") or b["tool_use_id"]) for b in used] == [("tool_use", "memory_search"), ("tool_result", "call-1")], "no call of the system's own is on the wire"
    assert prompt_mod.CONTEXT_CALL not in str(turns)
    # And the turn after it replays the same bytes: the context is part of the transcript, so the cache prefix holds.
    assert sdk_anthropic.turns(_loop_after_the_question(), "claude-sonnet-5-5") == turns
