"""Pair validity, by property: over random histories, after any pass every tool call has its result and every result its call, and a call's signed thinking stays with it."""

from __future__ import annotations

import random

import pytest

from core.compaction.domain import checkpoint, units
from tests.compaction.fakes import SYSTEM, Stub, ask, call, owner


def _history(rng: random.Random) -> list[dict]:
    out = [dict(SYSTEM), owner("start " + "s" * rng.randint(50, 3_000))]
    for n in range(rng.randint(3, 40)):
        kind = rng.choice(["talk", "tools", "tools", "parallel", "thinking"])
        if kind == "talk":
            out += [owner(f"q{n} " + "q" * rng.randint(10, 4_000), n + 2), {"role": "assistant", "content": f"a{n} " + "a" * rng.randint(10, 4_000)}]
            continue
        count = rng.randint(2, 4) if kind == "parallel" else 1
        ids = [f"c{n}_{k}" for k in range(count)]
        assistant = {"role": "assistant", "content": "", "tool_calls": [call(i, "bash", command=f"cmd {i}") for i in ids]}
        if kind == "thinking":
            assistant["reasoning"] = [{"type": "thinking", "text": "t", "signature": f"sig{n}"}]
        out.append(assistant)
        out += [{"role": "tool", "tool_call_id": i, "name": "bash", "content": f"out {i} " + "x" * rng.randint(0, 9_000)} for i in ids]
    return out


@pytest.mark.parametrize("seed", range(60))
@pytest.mark.parametrize("caller", ["auto", "overflow", "manual"])
def test_after_any_pass_every_call_has_its_result_and_every_result_its_call(seed, caller):
    rng = random.Random(seed)
    messages = _history(rng)
    window = rng.choice([None, 8_192, 16_384, 32_768])
    result, _ = ask(messages, window=window, caller=caller, summariser=Stub(window=rng.choice([None, 6_000, 12_000]), thinking=500))
    assert units.unpaired(result.messages) == set(), (seed, caller, window)
    if result.record is not None:
        out = result.messages
        for at, m in enumerate(out):
            if m.get("reasoning"):
                ids = {c["id"] for c in m["tool_calls"]} if m.get("tool_calls") else set()
                assert ids <= {r["tool_call_id"] for r in out[at + 1:at + 1 + len(ids)]}, "signed thinking stays with its call and results"
        assert out[0]["role"] == "system" and not any(m["role"] == "system" for m in out[1:])
        assert sum(checkpoint.is_summary(m) for m in out) <= 1


def test_the_request_the_summariser_is_sent_is_valid_at_every_level():
    sent = 0
    for seed in range(40):
        stub = Stub(window=3_000, thinking=500)
        ask(_history(random.Random(seed)), caller="manual", summariser=stub)
        if not stub.requests:
            continue
        sent += 1
        request = stub.requests[0]
        assert units.unpaired(request[:-1]) == set() and request[-1]["role"] == "user"
        assert (request[1] if request[0]["role"] == "system" else request[0])["role"] == "user", "a request opens with the owner's turn"
    assert sent > 20
