"""A router that accepts connections and never answers (`core/inference/attempt.py`, strikes)."""

from __future__ import annotations

import json
import pathlib

import pytest

from core.inference import attempt as attempt_mod
from core.inference.model import ModelUnavailable
from tests.inference.test_chain import (A, B, C, FakeSilent, Failing, Recorder, _on, _tiny_pool, ask,
                                        chain, chain_mod, fake_clock)

ROUTER, LOCAL = "http://router", "http://localhost:11434"
MODELS = [chain_mod.Member("custom", f"m{i}") for i in range(7)]


def _pool(monkeypatch, *, strikes: int | None = None) -> None:
    _tiny_pool(monkeypatch, pool=0.9, first=0.9, floor=0.05)
    monkeypatch.setenv("OPENASSIST_CHAIN_ATTEMPT_S", "0.3")
    if strikes is None:
        monkeypatch.delenv("OPENASSIST_CHAIN_STRIKES", raising=False)
    else:
        monkeypatch.setenv("OPENASSIST_CHAIN_STRIKES", str(strikes))


def _hung_router(db, monkeypatch):
    """Seven members behind a router that never answers, then one local member."""
    now = fake_clock(monkeypatch)
    hung = [_on(FakeSilent(now), ROUTER) for _ in MODELS]
    local = _on(Recorder(), LOCAL)
    return chain(db, *zip(MODELS, hung), (C, local)), hung, local


def _asked(hung) -> int:
    return sum(1 for m in hung if m.seen)


def test_the_reserve_alone_carries_the_hung_router(db, monkeypatch):
    _pool(monkeypatch, strikes=7)
    client, hung, local = _hung_router(db, monkeypatch)
    assert ask(client).text == f"{C.model} answering"
    assert _asked(hung) == 2 and local.seen


@pytest.mark.parametrize("bad", ["0", "-1", "two", "1.5", "nan"])
def test_a_bad_strike_count_refuses_naming_its_key(monkeypatch, bad):
    monkeypatch.setenv("OPENASSIST_CHAIN_STRIKES", bad)
    with pytest.raises(attempt_mod.ChainConfigError, match="OPENASSIST_CHAIN_STRIKES"):
        attempt_mod.validate()
    assert attempt_mod.strikes(strict=False) == 2, "a call-time reader degrades to the default"


def test_the_policy_bound_clamps_the_strike_count_and_a_bad_bound_names_its_key(
        tmp_path, monkeypatch):
    shipped = json.loads((pathlib.Path(__file__).resolve().parents[2] / "config" /
                          "policy.json").read_text())
    assert isinstance(shipped["agent"]["max_chain_strikes"], int)
    path = tmp_path / "policy.json"
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))
    path.write_text(json.dumps({**shipped, "agent": {**shipped["agent"], "max_chain_strikes": 3}}))
    monkeypatch.setenv("OPENASSIST_CHAIN_STRIKES", "9")
    assert attempt_mod.strikes() == 3
    path.write_text(json.dumps({**shipped, "agent": {**shipped["agent"], "max_chain_strikes": 0}}))
    with pytest.raises(attempt_mod.ChainConfigError, match="agent.max_chain_strikes"):
        attempt_mod.strikes()
    older = {**shipped, "agent": {k: v for k, v in shipped["agent"].items()
                                  if k != "max_chain_strikes"}}
    path.write_text(json.dumps(older))
    assert attempt_mod.strikes() == 9, "a deployed policy without the key still starts"


def test_strikes_last_the_turn_not_one_call(db, monkeypatch):
    """A second call in the same turn asks no member of the router the first call gave up on."""
    _pool(monkeypatch)
    client, hung, local = _hung_router(db, monkeypatch)
    ask(client)
    after_first = [len(m.seen) for m in hung]
    assert ask(client).text == f"{C.model} answering"
    assert [len(m.seen) for m in hung] == after_first


class Slow5xx(Recorder):
    """A router that answers only after a while, and with a 5xx."""

    def __init__(self, now: list[float], status=502, delay=0.15):
        super().__init__()
        self.now, self.status, self.delay = now, status, delay

    def chat(self, messages, *, model, first_token_s=None, **_kw):
        self.seen.append(first_token_s)
        self.now[0] += self.delay
        raise ModelUnavailable(f"{model} answered {self.status}", status=self.status,
                               human=str(self.status))


def test_a_hung_router_is_answered_by_the_local_member_inside_the_pool(db, monkeypatch):
    """With the shipped strike count, a hung router gets two shares and the local member answers."""
    _pool(monkeypatch)
    client, hung, local = _hung_router(db, monkeypatch)
    assert ask(client).text == f"{C.model} answering"
    assert sum(sum(m.seen) for m in hung) <= 0.6 + 1e-9, "the router was given two shares, no more"
    assert _asked(hung) == 2
    assert attempt_mod.ENDPOINT_DOWN in [s["reason"] for s in client.drain()]


def test_two_strikes_alone_carry_the_hung_router(db, monkeypatch):
    """Reserve off: the second strike marks the endpoint down and the local member answers."""
    _pool(monkeypatch)
    monkeypatch.setattr(attempt_mod.Down, "defer", lambda *_a, **_k: False)
    client, hung, local = _hung_router(db, monkeypatch)
    assert ask(client).text == f"{C.model} answering"
    assert _asked(hung) == 2


def test_with_neither_the_old_failure_comes_back(db, monkeypatch):
    """Negative control: no strikes and no reserve, and the hung router spends the whole pool."""
    _pool(monkeypatch, strikes=7)
    monkeypatch.setattr(attempt_mod.Down, "defer", lambda *_a, **_k: False)
    client, hung, local = _hung_router(db, monkeypatch)
    with pytest.raises(ModelUnavailable) as caught:
        ask(client)
    assert local.seen == [] and "time budget ran out" in str(caught.value)


def test_one_slow_provider_on_a_healthy_router_is_followed_by_the_next_member(db, monkeypatch):
    """One silent model does not mark its endpoint down: the next member on it is asked."""
    _pool(monkeypatch)
    _tiny_pool(monkeypatch, pool=60.0, first=60.0, floor=0.05)
    monkeypatch.setenv("OPENASSIST_CHAIN_ATTEMPT_S", "0.3")
    slow = _on(FakeSilent(fake_clock(monkeypatch)), ROUTER)
    next_one, local = _on(Recorder(), ROUTER), _on(Recorder(), LOCAL)
    client = chain(db, (A, slow), (B, next_one), (C, local))
    assert ask(client).text == f"{B.model} answering"
    assert next_one.seen and local.seen == []
    assert attempt_mod.ENDPOINT_DOWN not in [s["reason"] for s in client.drain()]


def test_with_one_strike_allowed_the_same_router_is_given_up_on(db, monkeypatch):
    """With strikes=1 one slow member marks the endpoint and its next member is passed over."""
    _pool(monkeypatch, strikes=1)
    slow = _on(FakeSilent(fake_clock(monkeypatch)), ROUTER)
    next_one, local = _on(Recorder(), ROUTER), _on(Recorder(), LOCAL)
    client = chain(db, (A, slow), (B, next_one), (C, local))
    assert ask(client).text == f"{C.model} answering"
    assert next_one.seen == []


def test_the_reserve_asks_the_other_endpoint_first_and_the_waiting_member_after(db, monkeypatch):
    """A member held back is not dropped: when the other endpoint fails it is still asked."""
    _pool(monkeypatch, strikes=7)
    now = fake_clock(monkeypatch)
    a, b, c = _on(FakeSilent(now), ROUTER), _on(FakeSilent(now), ROUTER), _on(Recorder(), ROUTER)
    local = _on(Failing(), LOCAL)
    client = chain(db, (A, a), (B, b), (C, c), (chain_mod.Member("custom", "loc"), local))
    assert ask(client).text == f"{C.model} answering"
    assert local.seen and c.seen


def test_a_router_that_502s_slowly_is_answered_by_the_local_member_inside_the_pool(db, monkeypatch):
    """Slow 5xx replies strike the router like silence does."""
    _pool(monkeypatch)
    now = fake_clock(monkeypatch)
    routed = [_on(Slow5xx(now), ROUTER) for _ in MODELS]
    local = _on(Recorder(), LOCAL)
    assert ask(chain(db, *zip(MODELS, routed), (C, local))).text == f"{C.model} answering"
    assert _asked(routed) == 2


def test_a_4xx_never_strikes(db, monkeypatch):
    """A slow 4xx is one model's refusal, never a strike against the endpoint."""
    _pool(monkeypatch)
    now = fake_clock(monkeypatch)
    refused = [_on(Slow5xx(now, status=404, delay=0.02), ROUTER) for _ in range(3)]
    good, local = _on(Recorder(), ROUTER), _on(Recorder(), LOCAL)
    members = (A, B, C, chain_mod.Member("custom", "ok"))
    assert ask(chain(db, *zip(members, [*refused, good]), (chain_mod.Member("custom", "loc"),
                                                          local))).text == "ok answering"
    assert local.seen == []
