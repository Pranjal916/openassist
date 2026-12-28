"""The stub's `cite-three:` ask is three memory searches in one reply, answered with `[1]` to `[3]` and a `[9]` nothing carries."""
from __future__ import annotations

import importlib.util
import io
import json
from pathlib import Path
from types import SimpleNamespace

from core.agent import toolbox as tools_mod

REPO = Path(__file__).resolve().parents[2]


def _stub():
    spec = importlib.util.spec_from_file_location("stub_provider", REPO / "deploy" / "stub_provider.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _asking(text, *more):
    return [{"role": "user", "content": text}, *more]


def test_cite_three_asks_for_three_read_tools_in_one_reply():
    calls = _stub()._tool_call(_asking("cite-three: triage my mail"))
    assert [c["function"]["name"] for c in calls] == ["memory_search"] * 3
    assert len({c["id"] for c in calls}) == 3
    assert [json.loads(c["function"]["arguments"])["query"] for c in calls] == ["kim", "marco", "dana"]
    assert "memory_search" in tools_mod.PARALLEL_SAFE, "the loop runs them together, which is the path this drives"


def test_the_results_are_answered_with_marks_three_of_which_are_listed():
    stub = _stub()
    done = _asking("cite-three: triage my mail", *[{"role": "tool", "content": f"[Source {n}]\nno matches"}
                                                    for n in (1, 2, 3)])
    assert stub._tool_call(done) is None
    said = stub._answer("stub-large", "key-12345", done)
    assert "answering on the key ending" in said
    assert all(f"[{n}]" in said for n in (1, 2, 3, 9)) and "TOOL-RESULT" not in said


def test_each_call_of_a_reply_streams_at_its_own_index():
    stub, wire = _stub(), io.BytesIO()
    fake = SimpleNamespace(send_response=lambda *_: None, send_header=lambda *_: None,
                           end_headers=lambda: None, wfile=wire)
    calls = stub._tool_call(_asking("cite-three: x"))

    stub.Stub._frames(fake, "stub-large", "", calls, {"prompt_tokens": 1})

    first = wire.getvalue().decode().split("\n\n")[0].removeprefix("data: ")
    assert [c["index"] for c in json.loads(first)["choices"][0]["delta"]["tool_calls"]] == [0, 1, 2]
