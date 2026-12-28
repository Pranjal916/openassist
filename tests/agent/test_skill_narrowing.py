"""A skill a run loads can only tighten it: after `load_skill` of a bundled skill that declares `tools:`, the rest of the run may call only those tools."""

from __future__ import annotations

import json
import shutil
import sqlite3
from pathlib import Path

import pytest

from core.agent import gate as loopgate
from core.agent import parallel
from core.agent import skill_ops
from core.agent import toolbox
from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.security import rails
from core.security.gateway_client import Decision
from core.skills import bundled as bundled_mod
from core.skills import registry as skills_mod
from core.types import Caps, Context, Task, now_ms
from tests.doubles import fresh_db

REPO = Path(__file__).resolve().parents[2]

pytestmark = pytest.mark.usefixtures("host_lane")


class _Call:
    def __init__(self, name: str, arguments: dict | None = None, id: str = "c1") -> None:
        self.name, self.arguments, self.id = name, arguments or {}, id


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path / "data"))
    c = fresh_db(tmp_path / "m.db")
    yield c
    c.close()


def _run(conn, trace_id: str) -> str:
    SqliteEventSink(conn).start_run(trace_id, "a task", "memory", "cheap",
                                    "provider:ollama-local", Caps(), now_ms())
    skill_ops.forget(trace_id)
    return trace_id


def _allow(**_kwargs):
    return Decision("allow", "allowed", "ok")


def _decide(conn, trace_id: str, call, *, offered=None):
    return loopgate.decide(call, conn=conn, task=Task(prompt="x", ns="memory"),
                           ctx=Context(trace_id=trace_id), workdir=Path("/workspace"),
                           decided={}, done={}, wall_s=60.0, authorize=_allow, offered=offered)


def _load(conn, trace_id: str, name: str = "curate") -> str:
    return toolbox.perform("load_skill", {"name": name}, conn=conn, ns="memory",
                           cwd=Path("/workspace"), trace_id=trace_id).text


def test_after_loading_curate_a_bash_call_is_refused_naming_the_skill(conn):
    trace = _run(conn, "t-narrow")
    assert _decide(conn, trace, _Call("bash", {"command": "ls"})).allowed, (
        "control: bash is allowed before the skill is loaded")

    assert "You curate a person's memory file" in _load(conn, trace)

    refused = _decide(conn, trace, _Call("bash", {"command": "ls"}))
    assert not refused.allowed and not refused.needs_approval
    assert refused.rule == "skill-narrowed"
    assert "curate" in refused.reason and "bash" in refused.reason
    for kept in ("memory_read", "memory_search"):
        assert _decide(conn, trace, _Call(kept, {"path": "MEMORY.md"})).allowed, kept
    assert not _decide(conn, trace, _Call("memory_write", {})).allowed


def test_a_group_holding_a_narrowed_tool_is_not_run_together(conn):
    trace = _run(conn, "t-group")
    calls = [_Call("memory_search", {"query": "a"}, "c1"), _Call("system_state", {}, "c2")]

    def group():
        return parallel.gate_the_group(
            calls, Task(prompt="x", ns="memory"), Context(trace_id=trace), Path("/workspace"),
            into={}, authorize=_allow)

    assert len(group()) == 2, "control: both reads group before the skill is loaded"
    _load(conn, trace)
    assert group() == []
    assert not _decide(conn, trace, calls[1]).allowed


def test_a_skill_that_declares_no_tools_narrows_nothing(conn, tmp_path, monkeypatch):
    root = tmp_path / "bundled"
    shutil.copytree(REPO / "core" / "skills" / "bundled" / "curate", root / "curate")
    skill_md = root / "curate" / "SKILL.md"
    skill_md.write_text(skill_md.read_text(encoding="utf-8").replace(
        "tools: memory_search, memory_read\n", "", 1), encoding="utf-8")
    monkeypatch.setattr(bundled_mod, "bundled_dir", lambda: root)
    policy = json.loads((REPO / "config" / "policy.json").read_text())
    policy["skills"] = [f"curate@sha256:{skills_mod.bundle_sha256(root / 'curate')}"]
    (tmp_path / "policy.json").write_text(json.dumps(policy))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(tmp_path / "policy.json"))
    monkeypatch.setenv("OPENASSIST_POLICY_OVERLAY", str(tmp_path / "none.json"))
    rails.forget()
    try:
        trace = _run(conn, "t-none")
        assert "You curate" in _load(conn, trace)
        assert skill_ops.narrowed_by(trace) == {}
        assert _decide(conn, trace, _Call("bash", {"command": "ls"})).allowed
    finally:
        rails.forget()


def test_a_refused_bundle_is_not_served_and_narrows_nothing(conn, tmp_path, monkeypatch):
    monkeypatch.setattr(bundled_mod, "pins", lambda: {"curate": "0" * 64})
    trace = _run(conn, "t-refused")
    said = _load(conn, trace)
    assert "refused" in said and "0" * 64 in said and "You curate" not in said
    assert skill_ops.narrowed_by(trace) == {}


def test_a_group_holding_load_skill_is_not_run_together(conn):
    trace = _run(conn, "t-loadgroup")
    calls = [_Call("load_skill", {"name": "curate"}, "c1"), _Call("system_state", {}, "c2")]
    assert parallel.gate_the_group(
        calls, Task(prompt="x", ns="memory"), Context(trace_id=trace), Path("/workspace"),
        into={}, authorize=_allow) == []


def test_a_failed_runs_read_keeps_every_entry_and_still_serves_the_skill(conn, monkeypatch):
    first = _run(conn, "t-first")
    _load(conn, first)

    class Broken:
        def execute(self, *a, **k):
            raise sqlite3.OperationalError("database is locked")

    skill_ops._prune(Broken())
    assert skill_ops.narrowed_by(first), "a failed read must not widen a run"

    closed = migrations.connect(":memory:")
    closed.close()
    served = skill_ops.load_skill(closed, "memory", {"name": "curate"}, trace_id=first)
    assert "You curate a person's memory file" in served, "a closed connection must still serve"
    assert skill_ops.narrowed_by(first), "serving through a closed connection dropped the entry"


# ------------------------------------------------------------------- restored after the coverage trim


def test_the_narrowing_belongs_to_the_run_that_loaded_the_skill(conn):
    """A skill loaded in one run never narrows another."""
    one, other = _run(conn, "t-one"), _run(conn, "t-other")
    _load(conn, one)
    assert not _decide(conn, one, _Call("bash", {"command": "ls"})).allowed
    assert _decide(conn, other, _Call("bash", {"command": "ls"})).allowed


def test_the_narrowing_of_a_finished_run_is_dropped_when_the_next_one_loads(conn):
    """A finished run's narrowing goes at the next load; a parked one's stays."""
    done, live = _run(conn, "t-done"), _run(conn, "t-live")
    _load(conn, done)
    conn.execute("UPDATE runs SET status = 'ok', ended_ts = ? WHERE trace_id = ?", (now_ms(), done))
    conn.commit()
    _load(conn, live)
    assert skill_ops.narrowed_by(done) == {} and skill_ops.narrowed_by(live)
    conn.execute("UPDATE runs SET status = 'needs_approval', ended_ts = ? WHERE trace_id = ?", (now_ms(), live))
    conn.commit()
    _load(conn, _run(conn, "t-third"))
    assert skill_ops.narrowed_by(live), "a parked run is not over"


@pytest.mark.parametrize("status", ["cancelled", "error"])
def test_a_stopped_run_that_can_be_resumed_keeps_its_narrowing(conn, status):
    """A cancelled or failed run can resume, so a later load keeps its narrowing."""
    stopped = _run(conn, f"t-{status}")
    _load(conn, stopped)
    conn.execute("UPDATE runs SET status = ?, ended_ts = ? WHERE trace_id = ?", (status, now_ms(), stopped))
    conn.commit()
    _load(conn, _run(conn, f"t-after-{status}"))
    assert skill_ops.narrowed_by(stopped)
    assert skill_ops.refusal(stopped, "system_state", ["system_state", "memory_read"])


def test_a_name_in_no_catalogue_is_unknown_tool_and_every_real_name_is_known():
    """A misspelt tool is refused as unknown, naming the nearest; MCP names, recall_output and every spec pass."""
    from core.inference.model import ToolCall

    call = ToolCall(id="c1", name="memory_serch", arguments={"query": "x"})
    refused = loopgate.decide(call, conn=None, task=Task(prompt="p", ns="memory"), ctx=Context(trace_id="t"),
                              workdir=None, decided={}, done={}, wall_s=10.0)
    assert (refused.allowed, refused.needs_approval, refused.rule) == (False, False, "unknown-tool")
    assert "nearest is memory_search" in refused.reason and "policy.json" not in refused.reason
    assert loopgate.unknown_tool("mcp__time__now") is None and loopgate.unknown_tool("recall_output") is None
    assert all(loopgate.unknown_tool(s["function"]["name"]) is None for s in toolbox.TOOL_SPECS)


def test_a_plugin_name_that_ends_in_one_the_run_holds_is_unknown_and_names_it():
    """`mcp__mcp__browser__browser_click` was sent on and refused as "no room was started for plugin mcp", naming nothing to call."""
    from types import SimpleNamespace

    spec = {"function": {"name": "mcp__browser__browser_click"}}
    rooms = SimpleNamespace(handles=lambda name: name == "mcp__browser__browser_click", specs=[spec])
    said = loopgate.unknown_tool("mcp__mcp__browser__browser_click", rooms)
    assert "No tool is called 'mcp__mcp__browser__browser_click'; the nearest is mcp__browser__browser_click" in said
    for sent_on in ("mcp__browser__browser_click", "mcp__elsewhere__tool", "mcp__time__now"):
        assert loopgate.unknown_tool(sent_on, rooms) is None, sent_on
