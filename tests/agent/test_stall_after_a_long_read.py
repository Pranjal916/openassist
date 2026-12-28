"""A turn never sits silent past the idle watchdog on a model that is only reading."""

from __future__ import annotations

import time

from core.agent import turn as turn_mod
from core.agent.turn import AgentLoop
from core.inference.model import SLOW, ChatResult, ModelUnavailable
from core.runs.record import STALLED
from core.types import Caps, Context, Task
from tests.agent.test_loop import brain, drive  # noqa: F401 -- `brain` is a fixture
from tests.agent.test_loop import pytestmark  # noqa: F401 -- the host lane


class Reading:
    """A deterministic slow model: each ask says nothing for `silent_s`, then fails as a stall, until ask number `answers_on`."""

    provider = "ollama-local"

    def __init__(self, silent_s: float, answers_on: int | None = None):
        self.silent_s, self.answers_on, self.asked, self.said = silent_s, answers_on, 0, []
        self.on_wait = lambda *wait: self.said.append(wait[3])

    def chat(self, *a, **k):
        self.asked += 1
        if self.asked == self.answers_on:
            return ChatResult(text="here it is", model="qwen2.5:7b-instruct", provider="ollama-local", tokens_in=5, tokens_out=3)
        time.sleep(self.silent_s)
        raise ModelUnavailable("the provider sent nothing for 236 s", status=SLOW, human="qwen2.5:7b-instruct sent nothing for 236 s")


def test_a_stall_longer_than_the_idle_watchdog_is_not_asked_again_and_ends_on_its_plain_line(brain, monkeypatch):  # noqa: F811
    monkeypatch.setenv("OPENASSIST_STREAM_IDLE_S", "0.05")
    monkeypatch.setattr(turn_mod, "_sleep", lambda _s: None)
    model = Reading(silent_s=0.1)
    loop = AgentLoop(brain, client=model, model="qwen2.5:7b-instruct")
    assert drive(loop, Task(prompt="x", ns="memory"), Context(), Caps())[-1].status == "error"
    assert model.asked == 1, "a model given minutes to read was asked to read it all again"
    assert turn_mod.RECOVERING not in model.said
    assert loop.last_output.split("\n\n")[0] == STALLED.format(said="qwen2.5:7b-instruct sent nothing for 236 s")


def test_a_short_stall_is_asked_again_and_the_line_says_so_once_the_wait_is_over(brain, monkeypatch):  # noqa: F811
    """A short stall is asked again, and the line says so once the wait is over."""
    monkeypatch.setattr(turn_mod, "_sleep", lambda _s: None)
    model = Reading(silent_s=0.0, answers_on=2)
    loop = AgentLoop(brain, client=model, model="qwen2.5:7b-instruct")
    assert drive(loop, Task(prompt="x", ns="memory"), Context(), Caps())[-1].status == "ok"
    assert model.said == [turn_mod.RECOVERING, turn_mod.ASKED_AGAIN.format(model="qwen2.5:7b-instruct")], "the 'waiting 15 s' line stayed up while the model was asked"
