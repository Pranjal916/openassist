"""How long a summary call may take: the owner's 180 s at least."""

from __future__ import annotations

import pytest

from core.compaction.adapters.summariser import ModelSummariser
from core.compaction.domain import numbers
from core.inference.model import ChatResult, prefill_allowance_s

POLICY_S = 180.0


class Client:
    """Records the keyword arguments of the call; `on_machine` is what its endpoint measured."""

    provider = "ollama-local"

    def __init__(self, on_machine: bool) -> None:
        self.on_machine, self.calls = on_machine, []

    def chat(self, messages, **kwargs):
        self.calls.append((list(messages), kwargs))
        return ChatResult(text="## Objective\nx", model="m", provider="ollama-local", tokens_in=900, tokens_out=60)


def _asked(on_machine: bool, *, prompt_chars: int = 1_000, target: int = 2_000, wall_s: float | None = None, policy_s: float = POLICY_S, monkeypatch=None) -> dict:
    from core.security import metered

    monkeypatch.setattr(metered, "record", lambda *a, **k: True)
    client = Client(on_machine)
    ModelSummariser(client, "m", ns="work", trace_id="t-1", tools=[], think=None, timeout_s=policy_s, wall_s=wall_s, thinking=2_048, first_token_s=60.0).summarise(
        [{"role": "user", "content": "w" * prompt_chars}], target=target, cap=numbers.summary_cap(target))
    return client.calls[0][1]


def test_even_the_smallest_checkpoint_on_this_machine_is_given_the_time_to_write_it_and_the_owner_can_give_more(monkeypatch):
    """The checkpoint is at least 2,000 tokens (`numbers.summary_target`), which at 8 a second is over four minutes: the owner's 180 s is the least, not the whole."""
    floor = _asked(True, monkeypatch=monkeypatch)["timeout_s"]
    assert floor > POLICY_S + 100 and floor >= 60.0 + numbers.write_allowance_s(2_000)
    assert _asked(True, policy_s=1_000.0, monkeypatch=monkeypatch)["timeout_s"] == 1_000.0, "an owner who waits longer is never cut short"


def test_a_long_cold_prompt_on_this_machine_is_given_the_time_to_read_it_and_the_time_to_write_the_checkpoint(monkeypatch):
    messages = [{"role": "user", "content": "w" * 100_000}]
    kwargs = _asked(True, prompt_chars=100_000, target=2_700, monkeypatch=monkeypatch)
    reading, writing = prefill_allowance_s(messages, []), numbers.write_allowance_s(2_700)
    assert reading > 250 and writing > 300, "the figures this test is about are over the policy's 180 s"
    assert kwargs["timeout_s"] >= 60.0 + reading + writing, "the wait covers the first word and then the whole checkpoint"


def test_the_wait_grows_with_the_checkpoint_asked_for(monkeypatch):
    small = _asked(True, prompt_chars=40_000, target=2_000, monkeypatch=monkeypatch)["timeout_s"]
    large = _asked(True, prompt_chars=40_000, target=10_000, monkeypatch=monkeypatch)["timeout_s"]
    assert large - small == pytest.approx(numbers.write_allowance_s(10_000) - numbers.write_allowance_s(2_000))


def test_a_call_to_a_provider_off_this_machine_keeps_the_owners_timeout_however_long_the_prompt(monkeypatch):
    """A cloud call streams promptly or is not going to: its first-word deadline is the one that fails it, and a longer read timeout would only hold a hung one."""
    assert _asked(False, prompt_chars=400_000, target=10_000, monkeypatch=monkeypatch)["timeout_s"] == POLICY_S


def test_the_wait_is_never_longer_than_what_is_left_of_the_runs_wall_clock(monkeypatch):
    assert _asked(True, prompt_chars=400_000, target=10_000, wall_s=240.0, monkeypatch=monkeypatch)["timeout_s"] == 240.0
    assert _asked(True, wall_s=2.0, monkeypatch=monkeypatch)["timeout_s"] == 5.0, "and never under the five seconds a call is given"


def test_a_chain_is_asked_where_its_answering_member_runs(monkeypatch):
    """The run's client is a chain: it has no `on_machine` of its own, it says where the member that answers runs."""
    class Chain(Client):
        on_machine = None

        def answering_on_machine(self) -> bool:
            return True

    from core.security import metered

    monkeypatch.setattr(metered, "record", lambda *a, **k: True)
    chain = Chain(False)
    ModelSummariser(chain, "m", ns="work", trace_id="t-1", tools=[], think=None, timeout_s=POLICY_S, thinking=2_048, first_token_s=60.0).summarise(
        [{"role": "user", "content": "w" * 100_000}], target=2_000, cap=numbers.summary_cap(2_000))
    assert chain.calls[0][1]["timeout_s"] > POLICY_S
