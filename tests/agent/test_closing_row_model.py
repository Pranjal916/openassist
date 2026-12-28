"""A run's closing row names the model that answered, never the alias the chain asked (`auto` on a router)."""

from __future__ import annotations

from types import SimpleNamespace

from core.agent.turn import AgentLoop
from core.types import Caps, Context, Task
from tests.agent.test_loop import ScriptedClient, allow_all, brain, drive, turn  # noqa: F401


def test_the_closing_row_is_filed_under_the_model_the_provider_named(brain, monkeypatch):  # noqa: F811
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = ScriptedClient(turn("", ("a", "memory_read", {"path": "memory/none.md"})), turn("never asked"))
    client.answering = SimpleNamespace(slug="freellmapi", model="auto")        # the row the chain asked: a router's alias
    client.answering_on_machine = lambda: False
    reply = client.turns[0]
    client.turns[0] = type(reply)(text=reply.text, model="gemini-2.5-flash", provider="freellmapi", tokens_in=20, tokens_out=8, tool_calls=reply.tool_calls)
    loop = AgentLoop(brain, client=client, model="auto")
    events = drive(loop, Task(prompt="hi", ns="memory"), Context(), Caps(max_model_calls=1))   # the second ask is over the cap: the run closes with a row of its own
    closing = [e for e in events if e.kind == "model_call" and e.status == "budget_exceeded"]
    assert closing and {e.model for e in events if e.kind == "model_call"} == {"gemini-2.5-flash"}, [(e.kind, e.model, e.status) for e in events]
