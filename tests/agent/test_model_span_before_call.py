"""The loop mints a model call's span BEFORE the call, and the call's own event carries that same id."""

from __future__ import annotations

import pytest

from core.agent.turn import AgentLoop
from core.inference.model import ChatResult
from core.security import metered
from core.types import Caps, Context, Task
from tests.agent.test_loop import ScriptedClient, allow_all, brain, drive, turn   # noqa: F401

pytestmark = pytest.mark.usefixtures("host_lane")


class Witness(ScriptedClient):
    """Records the span the SDK path would send, as it stands when `chat` is entered."""

    def __init__(self, *turns):
        super().__init__(*turns)
        self.spans: list[str] = []

    def chat(self, messages, **kwargs) -> ChatResult:
        answer = super().chat(messages, **kwargs)
        if self.seen and len(self.seen) > len(self.spans):
            self.spans.append(metered.span())
        return answer


def test_each_model_call_is_sent_the_span_its_event_carries(brain, monkeypatch):
    """Each model call is sent under the span its event row carries."""
    monkeypatch.setattr("core.agent.turn.authorize", allow_all)
    client = Witness(turn("", ("call_1", "memory_search", {"query": "bp"})), turn("done"))

    events = drive(AgentLoop(brain, client=client), Task(prompt="x", ns="memory"), Context(), Caps())

    model_calls = [e for e in events if e.kind == "model_call"]
    assert len(model_calls) == 2 and len(client.spans) == 2
    assert [e.span_id for e in model_calls] == client.spans, "the event's span is not the one the call was sent"
    assert all(len(s) == 32 for s in client.spans) and len(set(client.spans)) == 2
    assert metered.span() == "", "the span outlived its call"
