"""Who ends a child's capability when its run settles."""

from __future__ import annotations

import json

import pytest

from core import runtime
from core.agent.loop import runbus as runbus_mod
from core.security import turn as turn_mod
from core.agent.subagents import _shared
from core.agent.loop.outcome import RunRequest


@pytest.fixture
def launched(monkeypatch):
    """What `_start_on_this_process` hands the launch, and every capability it was asked to end."""
    seen: list[dict] = []
    ended: list[str] = []
    monkeypatch.setattr(runbus_mod, "launch", lambda *a, **k: seen.append(k) or "a-future")
    monkeypatch.setattr(turn_mod, "end_turn", lambda trace, **_k: ended.append(trace))
    return seen, ended


def _start(tmp_path):
    return _shared._start_on_this_process(tmp_path / "x.db", RunRequest(text="t", trace_id="child-1", source="subagent"), label="t",
                                          conversation_id=None, capability="the-childs-capability")


def test_the_agent_does_not_ask_for_a_route_it_is_not_granted(launched, monkeypatch, tmp_path):
    seen, ended = launched
    monkeypatch.setattr(runtime, "_role", "agent")
    _start(tmp_path)
    assert seen[0]["after"] is None and ended == []


@pytest.mark.parametrize("role", [None, "console"])
def test_anywhere_else_the_childs_capability_is_ended_when_the_run_settles(launched, monkeypatch, tmp_path, role):
    seen, ended = launched
    monkeypatch.setattr(runtime, "_role", role)
    _start(tmp_path)
    seen[0]["after"]()
    assert ended == ["child-1"]


def test_the_route_stays_ungranted_to_the_agent():
    """The fix is to stop asking, not to grant: `/turns/end` takes any trace id."""
    from pathlib import Path

    policy = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json").read_text())
    assert "/turns/end" not in policy["services"]["sentinel"]["agent"]
    assert "/turns/" in policy["services"]["sentinel"]["console"]
