"""Read-only tool calls from one turn, run together."""

from __future__ import annotations

import inspect

from core.agent import parallel as loopreads
from core.agent import toolbox as tools_mod
from core.agent.turn import AgentLoop


class _Call:
    def __init__(self, name, args=None, cid="s1"):
        self.name, self.arguments, self.id = name, args or {}, cid


class _Decision:
    def __init__(self, allowed=True, needs_approval=False):
        self.allowed, self.needs_approval = allowed, needs_approval
        self.rule, self.reason = "ok", ""


def _adapter(monkeypatch, *, decision=None):
    import core.agent.turn as loop_mod

    adapter = AgentLoop.__new__(AgentLoop)
    adapter.conn = None
    adapter.brains = ()
    asked = []

    def _authorize(**kwargs):
        asked.append(kwargs["tool"])
        return decision(kwargs["tool"]) if callable(decision) else _Decision()

    monkeypatch.setattr(loop_mod, "authorize", _authorize)
    return adapter, asked


class _Ctx:
    trace_id = "t"


class _Task:
    ns = "work"


# ============================================================ when it says yes ==

# ============================================================= when it declines ==


def test_one_tool_that_is_not_read_only_disqualifies_the_whole_turn(monkeypatch):
    adapter, asked = _adapter(monkeypatch)
    calls = [_Call("memory_read", {"a": 1}, "s1"), _Call("memory_write", {"b": 2}, "s2")]
    assert adapter._gate_the_group(calls, _Task(), _Ctx(), "/tmp", into={}) == []
    assert asked == []


def test_an_mcp_tool_is_never_in_a_group(monkeypatch):
    """It is a stranger's program. `declared_tools` is a claim about names, not effects."""
    adapter, _ = _adapter(monkeypatch)
    calls = [_Call("memory_read", {"a": 1}, "s1"), _Call("mcp__echo__shout", {}, "s2")]
    assert adapter._gate_the_group(calls, _Task(), _Ctx(), "/tmp", into={}) == []


def test_a_call_that_pauses_stops_the_attempt_and_keeps_what_was_decided(monkeypatch):
    adapter, asked = _adapter(
        monkeypatch,
        decision=lambda tool: _Decision(allowed=False, needs_approval=True)
        if tool == "memory_read" else _Decision())
    calls = [_Call("memory_search", {"query": "a"}, "s1"), _Call("memory_read", {"path": "b"}, "s2"),
             _Call("system_state", {}, "s3")]
    decided: dict = {}
    assert adapter._gate_the_group(calls, _Task(), _Ctx(), "/tmp", into=decided) == []
    assert asked == ["memory_search", "memory_read"], (
        "the gate was asked about a call the sequential loop would never reach")
    assert set(decided) == {"s1", "s2"}


def test_a_read_that_leaves_out_what_it_needs_is_never_asked_about_in_a_group(monkeypatch):
    """Invariant 4: a call whose action cannot be shown is told to the model, never a card."""
    adapter, asked = _adapter(monkeypatch)
    for broken in ({"arguments": '{"path": "a.md"}}\n</invoke>'}, {"_raw": '{"path": "a.md"'}, {}):
        calls = [_Call("memory_search", {"query": "a"}, "s1"), _Call("memory_read", broken, "s2")]
        decided: dict = {}
        assert adapter._gate_the_group(calls, _Task(), _Ctx(), "/tmp", into=decided) == []
        assert asked == [] and decided == {}, f"the gate was asked about a group holding an unreadable call: {broken}"


def test_a_denied_call_also_stops_the_attempt(monkeypatch):
    adapter, _ = _adapter(
        monkeypatch,
        decision=lambda tool: _Decision(allowed=False) if tool == "memory_read"
        else _Decision())
    calls = [_Call("memory_search", {"query": "a"}, "s1"), _Call("memory_read", {"path": "b"}, "s2")]
    assert adapter._gate_the_group(calls, _Task(), _Ctx(), "/tmp", into={}) == []


# ================================================================ the list itself ==


def test_the_parallel_safe_list_names_only_tools_that_exist():
    assert tools_mod.PARALLEL_SAFE <= set(tools_mod.tool_names())


def test_nothing_that_changes_anything_is_on_it():
    """Named individually and never derived."""
    for name in ("bash", "write_file", "memory_write", "edit_note", "delete_note",
                 "move_note", "set_setting", "create_standing_task"):
        assert name not in tools_mod.PARALLEL_SAFE, f"{name} can change something"


# =========================================================== the ordering property ==


def test_the_gate_runs_before_anything_is_executed():
    body = inspect.getsource(AgentLoop._run_task)
    gate_at = body.index("_gate_the_group(")
    run_at = body.index("_run_together(")
    assert gate_at < run_at, "a group is executed before it is gated"

    gate = inspect.getsource(loopreads.gate_the_group)
    assert "return []" in gate.split("if decision.needs_approval")[1][:80], (
        "a paused call no longer aborts the group")
