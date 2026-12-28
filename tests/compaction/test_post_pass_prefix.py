"""After a pass, what the model reads before the checkpoint is the same bytes as before it."""

from __future__ import annotations

import json

from core.agent.turn import AgentLoop
from core.compaction.adapters import loop as compaction_loop
from core.compaction.domain import checkpoint
from core.sessions import store as sessions_mod
from core.types import Caps, Context, Task
from tests.agent.test_loop import ScriptedClient, brain, pytestmark  # noqa: F401 -- `brain` is a fixture; the host lane
from tests.compaction.fakes import talk
from tests.doubles import asks_for_a_checkpoint

TOOLS = [{"type": "function", "function": {"name": "bash", "description": "run it", "parameters": {"type": "object", "properties": {"command": {"type": "string"}}}}},
         {"type": "function", "function": {"name": "memory_search", "description": "look in the notes", "parameters": {"type": "object", "properties": {"query": {"type": "string"}}}}}]


class Recording(ScriptedClient):
    """Keeps the keyword arguments of the checkpoint call, which the scripted client throws away."""

    def __init__(self, **kw):
        super().__init__(**kw)
        self.checkpoint_kwargs: list[dict] = []

    def chat(self, messages, **kwargs):
        if asks_for_a_checkpoint(messages):
            self.checkpoint_kwargs.append(kwargs)
        return super().chat(messages, **kwargs)


def _pass(brain, monkeypatch):  # noqa: F811
    session = sessions_mod.create(brain, title="t")
    brain.execute("INSERT INTO runs (trace_id, conversation_id, started_ts, task, ns, tier, adapter, status) VALUES ('t-1', ?, 1, 'x', 'memory', 'mid', 'ollama', 'running')", (session.id,))
    brain.commit()
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 32_768)
    client = Recording()
    loop = AgentLoop(brain, client=client, model="big")
    ctx = Context(trace_id="t-1", system_prompt="You are the assistant. Persona, memory head and model line.")
    task = Task(prompt="and the next thing?", ns="memory")
    loop.messages = loop._initial_messages(task, ctx)
    loop.messages[1:1] = talk(40, 3_000)[1:]                      # about 60k characters of history over the trigger, before the question
    before = list(loop.messages)
    loop._compacted(task, ctx, Caps(), tools=TOOLS, caller="overflow")
    assert [r.rung for r in loop.compactions] == ["summary"] and client.summarised == 1, "the pass this test is about did not happen"
    return loop, client, before, ctx, task


def test_a_pass_hands_back_the_system_message_it_was_given_not_a_copy_that_could_differ(brain, monkeypatch):  # noqa: F811
    loop, client, before, _, _ = _pass(brain, monkeypatch)
    assert loop.messages[0] is before[0] and loop.messages[0] == before[0]
    assert client.checkpoint_requests[0][0] is before[0], "the summary request begins with it too, so a provider reads its cache"
    assert not loop.compactions[0].prefix_reread


def test_the_summary_request_and_the_call_after_it_offer_the_tool_list_the_calls_before_offered(brain, monkeypatch):  # noqa: F811
    loop, client, _, _, _ = _pass(brain, monkeypatch)
    offered = loop._offered(TOOLS)
    assert json.dumps(client.checkpoint_kwargs[0]["tools"]) == json.dumps(offered), "the summary call carries the list the normal calls carry, byte for byte"
    assert [t["function"]["name"] for t in offered] == ["bash", "memory_search", "recall_output"], "recall_output is offered on every call, so a pass never adds a tool that moves the start of the request"
    assert json.dumps(loop._offered(TOOLS)) == json.dumps(offered), "and the call after the pass builds it the same"


def test_only_what_comes_after_the_system_message_is_new_after_a_pass(brain, monkeypatch):  # noqa: F811
    """The checkpoint, the owner's rows and the tail: the part no prefix cache can hold, so the first call after a pass reads about the size of the kept tail fresh whatever the checkpoint says."""
    loop, _, before, _, _ = _pass(brain, monkeypatch)
    assert checkpoint.SUMMARY_OPEN in str(loop.messages[1].get("content"))
    tail = [m for m in loop.messages[2:] if m in before]
    assert tail and loop.messages[-1] == before[-1], "the newest message is last, as it was"


def test_the_system_message_is_read_again_only_when_what_it_is_made_of_changed(brain, monkeypatch):  # noqa: F811
    """`_reread_system` composes the message the way `initial_messages` does, so a run whose persona, memory head and skills are unchanged is handed the very same text back."""
    loop, _, before, ctx, task = _pass(brain, monkeypatch)
    assert loop._reread_system(task, ctx, before[0]) is before[0]
    changed = loop._reread_system(task, Context(trace_id="t-1", system_prompt="A persona edited since the pin."), before[0])
    assert changed is not before[0] and changed["content"].startswith("A persona edited since the pin.")
    assert compaction_loop.Reread(lambda system: (_ for _ in ()).throw(RuntimeError("no disk"))).reread(before[0]) is before[0], "a failure to read leaves the message as it was"
