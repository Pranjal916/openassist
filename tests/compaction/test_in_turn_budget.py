"""A summary written while the owner waits has a hard budget, and the turn goes on without it."""

from __future__ import annotations

import dataclasses
import threading
import time

import httpx2
import pytest

from core.agent.turn import AgentLoop
from core.clients import hostd as hostd_client
from core.compaction.adapters import loop as loop_adapter
from core.compaction.adapters.summariser import ModelSummariser
from core.compaction.domain import numbers
from core.compaction.ports import SummaryLateError
from core.inference import cut as cut_mod
from core.inference import sdk
from core.inference.model import ChatResult, ProviderClient
from core.security import metered
from core.types import Caps, Context, Task
from tests.agent.test_loop import ScriptedClient, brain, drive, turn  # noqa: F401 -- `brain` is a fixture
from tests.agent.test_loop import pytestmark  # noqa: F401 -- the host lane
from tests.doubles import asks_for_a_checkpoint
from tests.inference.test_cut_by_stop import Silent

BUDGET_S = 1


@pytest.fixture
def silent(monkeypatch):
    stub = Silent()
    monkeypatch.setattr(sdk, "_transport", lambda: httpx2.HTTPTransport())
    monkeypatch.setattr(hostd_client, "base_url", lambda: f"http://127.0.0.1:{stub.port}")
    monkeypatch.setattr(hostd_client, "_token", lambda: "a-capability")
    monkeypatch.setattr(metered, "record", lambda *a, **k: True)
    yield stub
    stub.close()


def test_a_summary_on_this_machine_is_cut_at_its_budget_and_its_connection_is_closed(silent):
    """Over the real wire, to a model that is still reading (it says nothing): without the budget the call waits out its first-word deadline, minutes on a long prompt."""
    summariser = ModelSummariser(ProviderClient("ollama-local", on_machine=True), "qwen2.5:7b-instruct", ns="memory", trace_id="t-budget", tools=[], think=None,
                                 timeout_s=180.0, thinking=0, first_token_s=8.0, budget_s=BUDGET_S)
    began = time.monotonic()
    with pytest.raises(SummaryLateError, match=f"longer than {BUDGET_S} s"):
        summariser.summarise([{"role": "user", "content": "the earlier turns " * 50}, {"role": "user", "content": "summarise"}], target=2_000, cap=numbers.summary_cap(2_000))
    assert time.monotonic() - began < BUDGET_S + 2, "the summary was not cut at its budget"
    assert summariser.late is True
    assert silent.gone.wait(2), "the call was left open, so the model went on reading for a summary nobody would keep"


class SlowSummary(ScriptedClient):
    """A deterministic slow model on this machine: a checkpoint request says nothing until its call is cut (as the wire is, `core/inference/cut`) or 20 s pass, then answers; every
    other request answers at once."""

    on_machine = True

    def __init__(self, *turns):
        super().__init__(*turns)
        self.cut = threading.Event()

    def chat(self, messages, **kwargs):
        if not asks_for_a_checkpoint(messages):
            return super().chat(messages, **kwargs)
        self.summarised += 1
        with cut_mod.watched(metered.stoppable_trace() or "never-cut") as flight:
            ends = time.monotonic() + 20
            while not flight.stopped and time.monotonic() < ends:
                time.sleep(0.02)
        if flight.stopped:
            self.cut.set()
            return ChatResult(text="", model="qwen2.5:7b-instruct", provider="ollama")
        return ChatResult(text="Established: A, B and C. Still to do: D.", model="qwen2.5:7b-instruct", provider="ollama", tokens_in=600, tokens_out=30)


def test_a_turn_whose_summary_runs_past_the_budget_trims_older_steps_says_so_and_answers(brain, monkeypatch):  # noqa: F811
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 8_192)
    monkeypatch.setattr(loop_adapter, "policy", lambda: dataclasses.replace(loop_adapter.Policy(percent=75, max_prompt=200_000, seconds=180.0), seconds=float(BUDGET_S)))
    client = SlowSummary(turn("done"))
    adapter = AgentLoop(brain, client=client, model="qwen2.5:7b-instruct")
    said: list[tuple[str, dict]] = []
    adapter.announce = lambda kind, _trace, payload: said.append((kind, payload))
    adapter.messages = [{"role": "system", "content": "s"}, *[{"role": "user" if i % 2 == 0 else "assistant", "content": f"line {i} " + "x" * 2_500} for i in range(14)]]

    began = time.monotonic()
    events = drive(adapter, Task(prompt="and now", ns="memory"), Context(), Caps())
    took = time.monotonic() - began

    assert events[-1].status == "ok" and adapter.last_output == "done"
    assert took < BUDGET_S + 4, f"the turn waited {took:.1f} s for a summary past its {BUDGET_S} s budget"
    assert client.cut.is_set(), "the summary call was left running after the budget"
    [record] = adapter.compactions
    assert (record.rung, record.outcome) == ("summary", "fallback") and f"longer than {BUDGET_S} s" in record.fallback
    compacting = [payload for kind, payload in said if kind == "compacting"]
    assert compacting == [{"done": False, "on_machine": True, "budget_s": BUDGET_S}, {"done": True, "trimmed": True}]


def test_a_summary_inside_its_budget_is_kept_and_the_screen_is_not_told_anything_was_trimmed(brain, monkeypatch):  # noqa: F811
    monkeypatch.setattr("core.agent.turn.window_for", lambda *a, **k: 8_192)
    client = ScriptedClient(turn("done"))
    adapter = AgentLoop(brain, client=client, model="big")
    said: list[tuple[str, dict]] = []
    adapter.announce = lambda kind, _trace, payload: said.append((kind, payload))
    adapter.messages = [{"role": "system", "content": "s"}, *[{"role": "user" if i % 2 == 0 else "assistant", "content": f"line {i} " + "x" * 2_500} for i in range(14)]]
    drive(adapter, Task(prompt="and now", ns="memory"), Context(), Caps())
    assert [r.outcome for r in adapter.compactions] == ["summarised"]
    assert [payload for kind, payload in said if kind == "compacting"][-1] == {"done": True, "trimmed": False}
