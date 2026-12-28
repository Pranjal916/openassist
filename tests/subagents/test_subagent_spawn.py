"""The `spawn` tool and a background task's lifecycle: who is offered it, what the task is asked, what it may not do."""

from __future__ import annotations

import asyncio
import http.client
import json
import threading
import contextlib
import sqlite3
import time

import pytest

from core.agent import toolbox as tools_mod
from core.clients import cell as cell_client
from core.runs.record import ToolResult
from core.db import migrate as migrations
from core.runs import cancel as cancel_mod
from core.config import routing as dial_mod
from core.agent.loop import replay as replay_mod
from core.agent.loop import runbus
from core.agent.subagents import route as subagentroute
from core.agent.subagents import delivery as delivery_mod
from core.agent.subagents import follower as follower_mod
from core.agent.subagents import followup as followup_mod
from core.agent.subagents import slots as slots_mod
from core.agent.subagents import tasks as subagents
from core.agent.loop.outcome import RunOutcome, RunRequest
from core.sessions import store as sessions_mod
from core.types import CONTEXT_CALL, TASK_MODEL_CALLS, Caps, new_id, now_ms
from tests.doubles import answered_parent, parent_run
from tests.subagents.test_subagents import _load_stub, _wait, room  # noqa: F401
from tests.doubles import fresh_db

CHAIN = (("ollama-local", "qwen2.5:7b-instruct"),)


@pytest.fixture
def chained(monkeypatch):
    """A chat chain with one member, so a spawn has a route."""
    monkeypatch.setattr(dial_mod.Dial, "model_chain", lambda self, role: CHAIN)


def _spawned(result: str) -> dict:
    return json.loads(result)


def test_spawn_is_offered_to_a_chat_turn_and_nothing_else(room):
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    every = frozenset(tools_mod.tool_names())

    chat = parent_run(conn, conversation)
    # `heavy` only rides a turn the owner asked in Heavy (`tests/subagents/test_heavy.py`).
    assert subagents.offered(conn, chat) == every - {"heavy"}
    assert "spawn" in every

    for trace in (parent_run(conn, None, source="cli"),                     # openassist run
                  parent_run(conn, conversation, source="openai")):         # the compat face
        assert subagents.offered(conn, trace) == every - {"spawn", "heavy", "join"}, trace
    # A scheduled job is also never offered the tool that writes a task: a task cannot create another.
    job = parent_run(conn, None, source="job", job="briefing")
    assert subagents.offered(conn, job) == every - {"spawn", "heavy", "join", "create_standing_task"}

    child = subagents.create_row(conn, chat, "span-1", title="t", task="x")
    assert subagents.offered(conn, child) == every - {
        "spawn", "heavy", "join", "memory_write", "memory_edit_head", "delete_note", "move_note", "create_standing_task", "history_read", "system_state", "save_report"}
    # a research task tried `memory_edit_head` and its card sat in front of the owner until the task ended; the parent decides what is remembered.
    for verb in ("delete_note", "move_note", "memory_edit_head"):
        assert verb in subagents.offered(conn, chat), f"a chat turn is offered {verb}"
        assert verb not in subagents.offered(conn, child), f"a spawned task is offered {verb}"


def test_offered_fails_closed_when_the_row_cannot_be_read(room):
    """A run whose row cannot be read might be a background task, so it is offered what a background task is."""
    import sqlite3

    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    child = subagents.create_row(conn, parent_run(conn, conversation), "span-1", title="t")
    safe = frozenset(tools_mod.tool_names()) - subagents.WITHHELD

    class Unreadable:
        """The real connection, except that the `runs` table cannot be read."""

        def __init__(self, real):
            self.real = real

        def execute(self, sql, *args):
            if "FROM runs" in sql:
                raise sqlite3.OperationalError("database disk image is malformed")
            return self.real.execute(sql, *args)

    for broken, trace in ((conn, "no-such-run"), (None, child), (conn, None)):
        assert subagents.offered(broken, trace) == safe, (broken, trace)
    # A row that cannot be read might carry `tools=memory`, so it narrows to the memory readers.
    from core.agent.loop import toolflag
    assert subagents.offered(Unreadable(conn), child) == safe & toolflag.MEMORY_TOOLS


def test_a_task_is_offered_every_tool_but_the_withheld_whatever_its_spec_row_holds(room):
    """ONE RULE: a background task is offered the registry less `WITHHELD`."""
    import dataclasses

    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    child = subagents.create_row(conn, parent_run(conn, conversation), "span-1", title="t")
    replay_mod.checkpoint(conn, child, subagents.SPEC_CHECKPOINT,
                          {"tools": ["web_fetch", "memory_write", "spawn", "browser"],
                           "effort": "standard", "web": False})
    assert subagents.offered(conn, child) == (
        frozenset(tools_mod.tool_names()) - subagents.WITHHELD)
    assert [f.name for f in dataclasses.fields(subagents.SubagentSpec)] == [
        "task", "title", "effort", "web", "scope", "kind", "plugin"]


def test_the_loop_refuses_a_registry_tool_it_did_not_offer():
    """Offering is one half; a model that names a withheld tool anyway is refused before the guard."""
    from core.agent import gate as loopgate
    from core.inference.model import ToolCall
    from core.types import Context, Task

    call = ToolCall(id="c1", name="memory_write", arguments={"text": "x"})
    refused = loopgate.decide(
        call, conn=None, task=Task(prompt="p", ns="memory"), ctx=Context(trace_id="t"),
        workdir=None, decided={}, done={}, wall_s=10.0,
        offered=frozenset(tools_mod.tool_names()) - subagents.WITHHELD)
    assert refused.allowed is False and refused.needs_approval is False
    assert refused.rule == "not-offered"
    assert refused.reason == "memory_write is not available to this run"


def test_an_approved_call_to_a_withheld_tool_does_not_run(monkeypatch, tmp_path):
    """The parked call a resume executes is checked against the offered set too."""
    from core.agent.turn import AgentLoop
    from core.security.gateway_client import Decision
    from core.types import Context, Task
    from tests.agent.test_loop import ScriptedClient, drive, turn

    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    conn = fresh_db(tmp_path / "m.db")
    monkeypatch.setattr("core.agent.turn.authorize",
                        lambda **k: Decision("allow", "approved-by-owner", "ok"))
    ran = []
    monkeypatch.setattr("core.agent.toolbox.perform",
                        lambda *a, **k: ran.append(a) or ToolResult("ran"))
    adapter = AgentLoop(conn, client=ScriptedClient(turn("done")))
    adapter.offered = frozenset(tools_mod.tool_names()) - subagents.WITHHELD
    adapter.messages = [{"role": "user", "content": "x"}]
    adapter.approved_call = {"span_id": "c1", "tool": "memory_write",
                             "arguments": {"text": "The kettle was descaled in May."}}
    events = drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id="r-held"), Caps())
    assert ran == [], "a withheld tool ran on the strength of a tap"
    call = next(e for e in events if e.kind == "tool_call" and e.tool == "memory_write")
    assert call.allowed == 0 and call.status == "denied"
    told = next(m["content"] for m in adapter.messages if m.get("role") == "tool")
    assert "not available to this run" in told
    conn.close()


def test_a_background_task_is_sent_only_the_schemas_it_is_offered():
    from core.agent.turn import AgentLoop

    adapter = AgentLoop(None, client=object(), model="m")
    assert "spawn" in {s["function"]["name"] for s in adapter._registry()}
    adapter.offered = frozenset(tools_mod.tool_names()) - subagents.WITHHELD
    names = {s["function"]["name"] for s in adapter._registry()}
    assert "spawn" not in names and "memory_write" not in names and "bash" in names


def test_spawn_returns_at_once_and_the_report_lands_in_the_thread(room, chained):
    db_path, conn, script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)
    gate = script.hold(subagents.BRIEF_FRAME.format(title="look it up", task="find X"))

    said = tools_mod.execute("spawn", {"task": "find X", "title": "look it up",
                                       "effort": "light", "web": True},
                             conn=conn, ns="memory", cwd=None, trace_id=parent,
                             span_id="span-spawn")
    body = _spawned(said)
    assert set(body) == {"subagent", "title", "status", "model", "why", "model_calls", "note"}
    assert body["model_calls"] == subagents.CAPS.max_model_calls, "the parent and its trace see the helper's call cap"
    assert body["status"] == "queued" and body["title"] == "look it up"
    assert body["model"] == "ollama-local/qwen2.5:7b-instruct"
    assert body["why"] == "effort=light → background models"
    assert body["note"] == ("Runs in the background; its report lands in this chat. It asks for its own approvals, so do not do its work "
                            "yourself while it runs: wait for its report.")

    child = body["subagent"]
    row = conn.execute("SELECT parent_trace_id, parent_span_id, depth, title, effort, "
                       "route_why, conversation_id, source FROM runs WHERE trace_id = ?",
                       (child,)).fetchone()
    assert (row["parent_trace_id"], row["parent_span_id"], row["depth"]) == (
        parent, "span-spawn", 1)
    assert (row["title"], row["effort"], row["route_why"]) == (
        "look it up", "light", "effort=light → background models")
    assert row["conversation_id"] == conversation and row["source"] == "subagent"
    assert replay_mod.last_checkpoint(conn, child, subagents.SPEC_CHECKPOINT) == {
        "effort": "light", "web": True}

    # IT RETURNED WHILE THE TASK WAS STILL HELD: the report is not there yet.
    assert not conn.execute("SELECT 1 FROM messages WHERE trace_id = ?", (child,)).fetchone()
    gate.set()
    answered_parent(conn, conversation, parent)
    _wait(lambda: conn.execute("SELECT 1 FROM messages WHERE trace_id = ? AND kind = ?",
                               (child, "subagent")).fetchone(), what="the report")


@pytest.mark.parametrize("case", ["nested", "stopped", "limit", "no-route", "invalid"])
def test_a_refused_spawn_is_an_error_result_naming_what_it_measured(room, monkeypatch, case):
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)
    chain = CHAIN
    args = {"task": "find X", "title": "t"}
    if case == "nested":
        parent = subagents.create_row(conn, parent, "span-1", title="child")
    elif case == "stopped":
        cancel_mod.request(conn, parent)
    elif case == "limit":
        for n in range(subagents.spawn_limit()):
            subagents.create_row(conn, parent, f"span-{n}", title=f"t{n}")
    elif case == "no-route":
        chain = ()
    else:
        args = {"task": "find X"}
    monkeypatch.setattr(dial_mod.Dial, "model_chain", lambda self, role: chain)
    before = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]

    body = _spawned(subagents.spawn(conn, args, trace_id=parent, span_id="span-x"))

    assert body["is_error"] is True and body["error"] == f"spawn-{case}"
    expected = {
        "nested": "a background task cannot start another",
        "limit": "this turn has started 4 background tasks, the most one turn may",
        "invalid": "spawn needs a task and a title",
    }
    if case in expected:
        assert body["message"] == expected[case]
    assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == before


def _boom(*_args, **_kwargs):
    raise RuntimeError("can't start new thread")


@pytest.mark.parametrize("case, reason", [
    ("failed", "exception"), ("invalid", "malformed_call"), ("stopped", "not_run"),
    ("nested", "not_run"), ("limit", "not_run"), ("no-route", "not_run")])
def test_a_spawn_that_did_not_start_is_recorded_as_a_failure_with_its_reason(
        room, monkeypatch, case, reason):
    """`spawn` refuses in its text (`{"error": "spawn-…", "is_error": true}`)."""
    from core.runs import record as looprecord

    _db, conn, script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)
    chain, args = CHAIN, {"task": "find X", "title": "t"}
    if case == "failed":
        monkeypatch.setattr(runbus, "launch", _boom)
    elif case == "invalid":
        args = {"task": "find X"}
    elif case == "stopped":
        cancel_mod.request(conn, parent)
    elif case == "nested":
        parent = subagents.create_row(conn, parent, "span-1", title="child")
    elif case == "limit":
        for n in range(subagents.spawn_limit()):
            subagents.create_row(conn, parent, f"span-{n}", title=f"t{n}")
    else:
        chain = ()
    monkeypatch.setattr(dial_mod.Dial, "model_chain", lambda self, role: chain)

    result = tools_mod.perform("spawn", args, conn=conn, ns="memory", cwd=None,
                               trace_id=parent, span_id="span-x")

    assert _spawned(result.text)["error"] == f"spawn-{case}"
    recorded = {k: v for k, v in looprecord.recorded(result).items() if k != "ran_ms"}  # wall time, not the verdict
    assert recorded == {"status": "error", "says": result.text, "reason": reason}


def test_a_spawn_that_started_is_recorded_ok(room, chained):
    """The control for the refusals above, through the same door: a queued task is a call that worked."""
    from core.runs import record as looprecord

    _db, conn, script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)
    gate = script.hold(subagents.BRIEF_FRAME.format(title="look it up", task="find X"))

    result = tools_mod.perform("spawn", {"task": "find X", "title": "look it up"},
                               conn=conn, ns="memory", cwd=None, trace_id=parent,
                               span_id="span-spawn")

    assert _spawned(result.text)["status"] == "queued"
    assert looprecord.recorded(result)["status"] == "ok" and result.reason is None
    child = _spawned(result.text)["subagent"]
    gate.set()
    answered_parent(conn, conversation, parent)
    _wait(lambda: conn.execute("SELECT 1 FROM messages WHERE trace_id = ? AND kind = ?",
                               (child, "subagent")).fetchone(), what="the report")


def _only_child(conn, parent: str):
    rows = conn.execute("SELECT trace_id, status, output FROM runs WHERE parent_trace_id = ?",
                        (parent,)).fetchall()
    assert len(rows) == 1, f"{len(rows)} task rows under one spawn"
    return rows[0]


def _thread_rows(conn, child: str) -> list:
    return conn.execute("SELECT content, status FROM messages WHERE trace_id = ? AND kind = ?",
                        (child, subagents.KIND)).fetchall()


@pytest.mark.parametrize("fails", ["launch", "checkpoint"])
def test_a_spawn_whose_task_cannot_start_ends_it_reports_it_once_and_says_so(
        room, chained, monkeypatch, fails):
    """A failure after it — the spec's checkpoint, the launch."""
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)
    monkeypatch.setattr(runbus if fails == "launch" else replay_mod,
                        "launch" if fails == "launch" else "checkpoint", _boom)

    body = _spawned(subagents.spawn(conn, {"task": "find X", "title": "look it up"},
                                    trace_id=parent, span_id="span-spawn"))

    assert body["is_error"] is True and body["error"] == "spawn-failed"
    assert body["message"] == ("the background task could not start: "
                               "RuntimeError: can't start new thread")
    child = _only_child(conn, parent)
    assert child["status"] == "error"
    assert child["output"] == body["message"]
    answered_parent(conn, conversation, parent)
    _wait(lambda: _thread_rows(conn, child["trace_id"]), what="the report")
    time.sleep(0.2)
    rows = _thread_rows(conn, child["trace_id"])
    assert len(rows) == 1 and rows[0]["status"] == "error"
    assert rows[0]["content"] == (
        "Background · look it up · error\n\n"
        "the background task could not start: RuntimeError: can't start new thread")


def test_a_spawn_failure_names_only_the_exceptions_type_and_a_capped_first_line(
        room, chained, monkeypatch):
    """`reason` is read by the model (the tool's refusal) and by the thread (the row it settles)."""
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)
    first_line = "POST https://gateway.internal/relay failed" + "!" * 300
    leaked = "full request body: {\"api_key\": \"sk-live-should-not-leak\"}"

    def _leaky(*_args, **_kwargs):
        raise RuntimeError(f"{first_line}\n{leaked}")

    monkeypatch.setattr(runbus, "launch", _leaky)

    body = _spawned(subagents.spawn(conn, {"task": "find X", "title": "look it up"},
                                    trace_id=parent, span_id="span-spawn"))

    assert body["error"] == "spawn-failed"
    assert body["message"] == (
        "the background task could not start: RuntimeError: " + first_line[:200])
    assert leaked not in body["message"] and "api_key" not in body["message"]
    assert len(body["message"]) < len(first_line) + len(leaked)
    child = _only_child(conn, parent)
    assert child["output"] == body["message"], 'the row must not repeat what the model was spared'


def test_in_the_room_a_task_that_cannot_start_is_announced_for_the_door_to_report(
        room, chained, monkeypatch):
    """There the failed task is announced on its turn's topic exactly as a launch announces one."""
    from core import runtime

    _db, conn, _script = room
    monkeypatch.setattr(runtime, "_role", "agent")
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)
    runbus.register(parent)
    monkeypatch.setattr(runbus, "launch", _boom)

    body = _spawned(subagents.spawn(conn, {"task": "find X", "title": "look it up"},
                                    trace_id=parent, span_id="span-spawn"))

    assert body["error"] == "spawn-failed"
    child = _only_child(conn, parent)
    assert child["status"] == "error"
    announced = [p for name, p in runbus.backlog_of(parent) if name == "subagent"]
    assert announced == [{"subagent": child["trace_id"], "title": "look it up",
                          "status": "error", "model": None,
                          "why": "effort=standard → chat chain"}]
    time.sleep(0.2)
    assert _thread_rows(conn, child["trace_id"]) == [], "the room wrote the thread"


def test_the_subagent_request_is_stated_exactly():
    spec = subagents.SubagentSpec(task="find X and cite it", title="find X", effort="light")
    parent = RunRequest(text="q", trace_id="p", allow_cloud=False, ns="memory", tier="auto",
                        caps=Caps(max_budget_usd=0.25), interactive=True,
                        history=({"role": "user", "content": "earlier"},), source="chat")
    route = subagentroute.resolve(spec, parent, dial=dial_mod.Dial({}))
    request = subagents.request_for(spec, parent, route, trace_id="child")

    # UNATTENDED IS FALSE: True would turn every card this task raises into a silent deny.
    assert request.unattended is False
    assert request.interactive is False and request.job is None
    assert request.role == "chat" and request.source == "subagent"
    assert request.allow_cloud is False, "a task never reaches further than its parent"
    assert request.caps == Caps(max_tokens=120_000, max_tool_calls=30,
                                max_wall_clock_s=900.0, max_budget_usd=0.25, max_model_calls=TASK_MODEL_CALLS)
    assert request.history == () and request.history_of is None
    assert request.text == "Background task: find X\n\nfind X and cite it"
    assert request.wait_budget_s == 300.0 and request.trace_id == "child"

    open_parent = RunRequest(text="q", trace_id="p", allow_cloud=True)
    assert subagents.request_for(spec, open_parent, route, trace_id="c").caps.max_budget_usd \
        is None
    assert subagents.request_for(spec, open_parent, route, trace_id="c").allow_cloud is True


def test_a_resumed_parent_is_read_from_its_row_and_never_wider(room):
    _db, conn, _script = room
    trace = parent_run(conn, None)
    with conn:
        conn.execute("UPDATE runs SET ns = 'health', tier = 'hard' WHERE trace_id = ?",
                     (trace,))
    rebuilt = subagents.parent_request(conn, trace)
    assert (rebuilt.ns, rebuilt.tier) == ("health", "hard"), "a mid-resume spawn keeps the brain"
    assert subagents.parent_request(conn, trace).allow_cloud is False, "no route: pinned"
    with conn:
        conn.execute("UPDATE runs SET route = ? WHERE trace_id = ?",
                     (json.dumps({"local_only": False}), trace))
    assert subagents.parent_request(conn, trace).allow_cloud is True
    live = RunRequest(text="q", trace_id=trace, allow_cloud=False)
    with subagents.as_parent(live):
        assert subagents.parent_request(conn, trace) is live


def test_a_resumed_parent_carries_the_space_the_console_filed_its_chat_under(room):
    """A spawn from a resumed leg (or a stuck task's retry) rebuilds its parent from the row."""
    from core.sessions import rail as rail_mod

    _db, conn, _script = room
    conn.execute("INSERT INTO spaces (name, manifest, source, installed_at) VALUES ('health', ?, 'checked:health', 1)", (json.dumps({"memory": {"area": "health"}}),))
    conn.commit()
    session = sessions_mod.create(conn, source="chat").id
    assert rail_mod.set_space(conn, session, "health")
    trace = parent_run(conn, session)
    with conn:
        conn.execute("UPDATE sessions SET space = NULL WHERE id = ?", (session,))
    rebuilt = subagents.parent_request(conn, trace)
    assert (rebuilt.space_is_pinned, rebuilt.pinned_space) == (True, "health")
    spec = subagents.SubagentSpec.from_arguments({"task": "find X", "title": "find X"})
    child = subagents.request_for(spec, rebuilt, subagentroute.SubagentRoute(role="chat", why="test"), trace_id="c")
    assert (child.space_is_pinned, child.pinned_space) == (True, "health")


def test_the_route_seam_is_pure_and_names_its_reason():
    unset = dial_mod.Dial({})
    for effort, why in (("light", "effort=light → chat chain (no background model set)"),
                        ("standard", "effort=standard → chat chain"),
                        ("nonsense", "effort=standard → chat chain")):
        spec = subagents.SubagentSpec(task="t", title="t", effort=effort)
        assert subagentroute.resolve(spec, None, dial=unset) == subagentroute.SubagentRoute(
            "chat", why)


def test_role_and_wait_budget_cross_the_wire_and_the_role_picks_the_chain():
    from core.agent.loop import run as run_mod

    request = RunRequest(text="t", role="chat", wait_budget_s=300.0, source="subagent")
    back = RunRequest.from_dict(json.loads(json.dumps(request.to_dict())))
    assert back == request

    asked = []

    class Dial:
        def model_chain(self, role):
            asked.append(role)
            return ()

    run_mod._role_chain(Dial(), RunRequest(text="t", role="utility"))
    run_mod._role_chain(Dial(), RunRequest(text="t", interactive=True))
    run_mod._role_chain(Dial(), RunRequest(text="t"))
    assert asked == ["utility", "chat", "chat"]


def test_the_chains_wait_budget_is_the_runs_not_the_module_constant():
    from core.inference import chain as chain_mod
    from core.inference import model as model_mod
    from core.inference.model import ChatResult

    class Wire:
        wait_budget_s = None

        def chat(self, messages, **kw):
            seen.append(self.wait_budget_s)
            return ChatResult(text="ok", model="m", provider="p", tokens_in=1, tokens_out=1)

    import sqlite3

    seen: list = []
    member = chain_mod.Member("p", "m")
    conn = sqlite3.connect(":memory:")
    chain_mod.ChainClient([(member, Wire(), None)], conn=conn, fallback=False,
                          wait_budget_s=300.0).chat([{"role": "user", "content": "x"}])
    chain_mod.ChainClient([(member, Wire(), None)], conn=conn, fallback=False).chat(
        [{"role": "user", "content": "x"}])
    assert seen == [300.0, model_mod.TURN_MAX_RETRY_AFTER_S]


def test_a_report_read_back_through_memory_search_counts_as_outside_content():
    from core.memory.app import episodic

    report = f"- 2026-09-27 · conversation abcd1234 · {episodic.OUTSIDE_ROLE}: the page said"
    mine = "- 2026-09-27 · conversation abcd1234 · assistant: I said"
    assert tools_mod.outside_content("memory_search", report) is True
    assert tools_mod.outside_content("memory_search", mine) is False
    assert tools_mod.outside_content("memory_search") is False
    assert tools_mod.outside_content("web_fetch") is True


def test_one_legs_clean_end_does_not_widen_while_another_waits():
    """Narrowing is held per leg."""
    slots = subagents.SubagentSlots(2)
    a = subagents.LegWaits(True, slots)
    b = subagents.LegWaits(True, slots)
    a.hook(lambda *w: None)("m", 1.0, 0)
    a.hook(lambda *w: None)("m", 1.0, 0)          # a second wait on one leg is one hold
    assert slots.width == 1
    b.ended()
    assert slots.width == 1, "a clean leg widened the room while another was still waiting"
    a.ended()
    assert slots.width == 2
    a.ended()                                       # idempotent: nothing left to release
    assert slots.width == 2

    foreground = subagents.LegWaits(False, slots)
    foreground.hook(lambda *w: None)("m", 1.0, 0)
    assert slots.width == 2, "a foreground wait holds no slot and narrows nothing"


def test_a_leg_that_waits_releases_its_hold_when_it_ends_or_raises(room):
    db_path, conn, script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)
    real = script.execute

    async def execute(conn_, request, **hooks):
        if "waits" in request.text:
            hooks["on_wait"]("m", 1.0, now_ms() + 1000)
        if "raises" in request.text:
            raise RuntimeError("the leg fell over after its wait")
        return await real(conn_, request, **hooks)

    from core.agent.loop import run as run_mod

    run_mod.execute_task = execute   # restored by the room fixture's monkeypatch

    def launch(text):
        child = subagents.create_row(conn, parent, f"span-{text}", title=text, task=text)
        return runbus.launch(db_path, RunRequest(text=text, trace_id=child,
                                                 source="subagent"),
                             kind="subagent", finish=None, conversation_id=conversation)

    # B is running first; A starts beside it and waits out a rate limit.
    b_gate, a_gate = script.hold("B is clean"), script.hold("A waits")
    b = launch("B is clean")
    _wait(lambda: "B is clean" in script.started, what="B to start")
    a = launch("A waits")
    _wait(lambda: slots_mod.SLOTS.width == 1, what="A to narrow the room")
    b_gate.set()
    b.result(timeout=10)
    assert slots_mod.SLOTS.width == 1, "B's clean end widened the room while A still waits"
    a_gate.set()
    a.result(timeout=10)
    assert slots_mod.SLOTS.width == slots_mod.effective_slots()

    with pytest.raises(RuntimeError):
        launch("C waits and raises").result(timeout=10)
    assert slots_mod.SLOTS.width == slots_mod.effective_slots(), "a raising leg kept its hold"

    runbus.launch(db_path, RunRequest(text="fg waits", trace_id=new_id(), source="chat"),
                  conversation_id=conversation).result(timeout=10)
    assert slots_mod.SLOTS.width == slots_mod.effective_slots()


def test_a_resumed_leg_takes_a_slot_and_a_stop_during_the_wait_ends_it(room):
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)
    child = subagents.create_row(conn, parent, "span-1", title="t")
    with conn:
        conn.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = ?", (child,))

    foreground = subagents.resumed_leg(conn, parent)
    assert foreground.go and slots_mod.SLOTS.held == 0

    leg = subagents.resumed_leg(conn, child)
    assert leg.go and slots_mod.SLOTS.held == 1
    leg.end()
    assert slots_mod.SLOTS.held == 0

    slots_mod.SLOTS.acquire()
    slots_mod.SLOTS.acquire()                      # both slots taken
    waiting: list = []
    thread = threading.Thread(target=lambda: waiting.append(
        subagents.resumed_leg(migrations.connect(_db), child)))
    thread.start()
    time.sleep(0.3)
    assert not waiting, "a resumed leg waits for a slot like a first leg"
    cancel_mod.request(conn, child)
    thread.join(timeout=5)
    assert waiting and waiting[0].go is False
    assert slots_mod.SLOTS.held == 2


def test_a_leg_that_has_not_ended_delivers_nothing_whatever_its_caller_says(room):
    """The row decides."""
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)
    child = subagents.create_row(conn, parent, "span-1", title="look")
    answered_parent(conn, conversation, parent)
    with conn:
        conn.execute("UPDATE runs SET status = 'running' WHERE trace_id = ?", (child,))
    said = "cannot resume: another resume claimed the run first (it is running now)"
    assert subagents.deliver_leg(conn, RunOutcome(child, "error", said)) == {}
    assert not conn.execute("SELECT 1 FROM messages WHERE trace_id = ?", (child,)).fetchone()


def _parked_run(conn, trace: str, *, conversation: str | None = None,
                parent: str | None = None) -> None:
    """A run parked on a card, with the checkpoint a resume continues from."""
    with conn:
        conn.execute(
            "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
            "conversation_id, parent_trace_id, depth) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (trace, "t", "memory", "auto", "provider:ollama-local", now_ms(),
             "needs_approval", conversation, parent, 1 if parent else 0))
    replay_mod.checkpoint(conn, trace, "messages", [{"role": "user", "content": "t"}])
    replay_mod.checkpoint(conn, trace, "pending_approval", {
        "span_id": "held", "tool": "bash", "arguments": {"command": "true"}})
    with conn:
        conn.execute(
            "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
            "input_digest, decision, decided_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
            (trace, "held", "memory", "bash", "irreversible", "held", now_ms(), "$ true",
             "approved", "2026-09-27T12:00:00Z"))


@pytest.mark.parametrize("background", [True, False])
def test_a_losing_resume_publishes_nothing_on_the_winners_topic(room, monkeypatch,
                                                                background):
    """Two resumes race; the winner claims the run, and the loser returns its answer to its own caller only."""
    from core.agent.loop import resume as resume_mod

    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation) if background else None
    trace = new_id()
    _parked_run(conn, trace, conversation=conversation, parent=parent)
    real = replay_mod.claim_resume

    def the_other_resume_wins(conn_, plan, **_kwargs):
        assert real(conn_, plan), "the winner's claim"
        return False                      # this resume read the same plan, and lost

    monkeypatch.setattr(replay_mod, "claim_resume", the_other_resume_wins)
    runbus.reopen(trace)
    outcome = asyncio.run(resume_mod.resume_run(conn, trace))

    assert outcome.status == "error" and "another resume claimed" in outcome.output
    assert outcome.superseded_underneath is True and outcome.stopped_underneath is False
    assert [n for n, _ in runbus.backlog_of(trace) if n in runbus.TERMINAL] == [], "the loser ended the winner's topic"
    assert conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                        (trace,)).fetchone()["status"] == "running"


def test_a_resume_that_loses_to_a_stop_still_ends_the_topic(room, monkeypatch):
    """The other half of the rule: when a stop won, nobody else will end the topic a room reopened for this leg."""
    from core.agent.loop import resume as resume_mod

    _db, conn, _script = room
    trace = new_id()
    _parked_run(conn, trace)

    def a_stop_lands_first(conn_, plan, **_kwargs):
        with conn_:
            conn_.execute("UPDATE runs SET status = 'cancelled' WHERE trace_id = ?",
                          (plan.trace_id,))
        return False

    monkeypatch.setattr(replay_mod, "claim_resume", a_stop_lands_first)
    runbus.reopen(trace)
    outcome = asyncio.run(resume_mod.resume_run(conn, trace))
    assert outcome.stopped_underneath is True and outcome.superseded_underneath is False
    assert [n for n, _ in runbus.backlog_of(trace) if n in runbus.TERMINAL] == ["done"]


def test_the_follower_rides_past_a_false_ending_and_delivers_the_real_report(room,
                                                                            monkeypatch):
    """A `done` that arrives while the row still says `running` is not this run's ending."""
    from core.clients import cell as cell_client

    db_path, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)
    child = subagents.create_row(conn, parent, "span-1", title="look")
    answered_parent(conn, conversation, parent)
    # LEG 0 PARKED ON A CARD, its bubble in the thread; the tap resumed it as leg 1.
    with conn:
        conn.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = ?", (child,))
    subagents.deliver_leg(conn, RunOutcome(child, "needs_approval", "look wants to run"))
    with conn:
        conn.execute("UPDATE runs SET status = 'running', resumed_count = 1 "
                     "WHERE trace_id = ?", (child,))

    async def stream(trace_id):
        yield "accepted", {"trace_id": trace_id}
        yield "resumed", {}
        yield runbus.THE_LIVE_EDGE, {}
        yield "done", {"trace_id": trace_id, "status": "error", "resumed": True,
                       "output": "cannot resume: another resume claimed the run first"}
        await asyncio.sleep(0.2)
        with migrations.connect(db_path) as own:
            own.execute("UPDATE runs SET status = 'ok', output = 'the real report', "
                        "ended_ts = ? WHERE trace_id = ?", (now_ms(), trace_id))
        yield "done", {"trace_id": trace_id, "status": "ok", "output": "the real report"}

    monkeypatch.setattr(cell_client, "stream_turn", stream)
    assert subagents.follow_in_the_room(db_path, child, after_the_pause=True)
    _wait(lambda: conn.execute("SELECT 1 FROM messages WHERE trace_id = ? AND status <> ?",
                               (child, "needs_approval")).fetchone(), what="the report")
    time.sleep(0.3)
    rows = conn.execute("SELECT kind, status, content FROM messages WHERE trace_id = ? "
                        "ORDER BY id", (child,)).fetchall()
    assert [(r["kind"], r["status"]) for r in rows] == [("subagent", "needs_approval"),
                                                        ("subagent", "ok")]
    assert "the real report" in rows[1]["content"]
    assert all("another resume claimed" not in r["content"] for r in rows)


def test_record_outcome_writes_a_subagent_leg_as_its_own_row_once(room):
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)
    child = subagents.create_row(conn, parent, "span-1", title="look")
    answered_parent(conn, conversation, parent)
    with conn:
        conn.execute("UPDATE runs SET status = 'ok', output = 'found it', ended_ts = ? "
                     "WHERE trace_id = ?", (now_ms(), child))
    outcome = RunOutcome(child, "ok", "found it")

    sessions_mod.record_outcome(conn, child, outcome, deliver_leg=subagents.deliver_leg)
    sessions_mod.record_outcome(conn, child, outcome, deliver_leg=subagents.deliver_leg)

    rows = conn.execute("SELECT kind, status, content FROM messages WHERE trace_id = ?",
                        (child,)).fetchall()
    assert [(r["kind"], r["status"]) for r in rows] == [("subagent", "ok")]
    assert "found it" in rows[0]["content"]


def _block_the_leg(monkeypatch):
    """Stub the executor at its seam, holding the resumed leg until released."""
    release = threading.Event()
    entered = threading.Event()

    async def _executed(task, route, ctx, sink, **kwargs):
        entered.set()
        while not release.is_set():
            await asyncio.sleep(0.02)
        return "ok", "the leg's report", 1

    monkeypatch.setattr("core.agent.loop.run.execute_provider", _executed)
    return entered, release


def test_approving_a_subagents_card_answers_at_once_and_the_leg_reports_later(
        monkeypatch, tmp_path):
    from tests.doubles import shown
    from tests.security.test_edit_before_approve import AUTH, TOKEN, _paused_run

    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.delenv("OPENASSIST_CELL_URL", raising=False)
    monkeypatch.setattr(slots_mod, "SLOTS", subagents.SubagentSlots(2))
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    client = TestClient(create_app(db_path))
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation, status="ok")
    approval_id = _paused_run(conn)
    with conn:
        conn.execute("UPDATE runs SET parent_trace_id = ?, depth = 1, conversation_id = ? "
                     "WHERE trace_id = 'trace-edit'", (parent, conversation))
    replay_mod.checkpoint(conn, 'trace-edit', subagents.SPEC_CHECKPOINT, {"effort": "standard", "web": False})
    entered, release = _block_the_leg(monkeypatch)

    started = time.monotonic()
    response = client.post(f"/api/v1/approvals/{approval_id}/decide", headers=AUTH,
                           json={"content_sha256": shown(client, approval_id),
                                 "decision": "approve"})
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["resumed"] is True and body["background"] is True
    assert body["trace_id"] == "trace-edit"
    assert entered.wait(5) and time.monotonic() - started < 5
    assert not conn.execute("SELECT 1 FROM messages WHERE trace_id = 'trace-edit' AND kind = "
                            "'subagent' AND status = 'ok'").fetchone(), (
        "the tap answered before the leg ended")

    again = client.post(f"/api/v1/approvals/{approval_id}/decide", headers=AUTH,
                        json={"content_sha256": shown(client, approval_id),
                              "decision": "approve"})
    assert again.status_code == 409, "a double tap starts nothing"
    assert subagents.resume_in_the_background(conn, "trace-edit", db_path=db_path) is False, 'the leg is claimed'

    release.set()
    _wait(lambda: conn.execute(
        "SELECT 1 FROM messages WHERE trace_id = 'trace-edit' AND kind = 'subagent' "
        "AND status = 'ok'").fetchone(), what="the resumed leg's report")
    ordinary = conn.execute("SELECT COUNT(*) FROM messages WHERE trace_id = 'trace-edit' "
                            "AND kind IS NULL").fetchone()[0]
    assert ordinary == 0, "a background leg never lands as an ordinary assistant turn"
    conn.close()


def test_in_the_room_the_door_asks_the_room_and_follows_the_leg(room, monkeypatch):
    from core.clients import cell as cell_client

    db_path, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    child = subagents.create_row(conn, parent_run(conn, conversation), "span-1", title="t")
    with conn:
        conn.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = ?", (child,))
    replay_mod.checkpoint(conn, child, subagents.SPEC_CHECKPOINT, {"effort": "standard", "web": False})
    monkeypatch.setattr(replay_mod, "plan_resume",
                        lambda *a, **k: type("Plan", (), {"resumable": True})())
    posted, followed = [], []
    monkeypatch.setattr(cell_client, "configured", lambda: True)
    monkeypatch.setattr(cell_client, "post_resume",
                        lambda trace, here=False, **_kwargs: posted.append((trace, here)) or {})
    # `resume_in_the_background` (core.agent.subagents.legs) imports this name fresh from
    # core.agent.subagents.follower on every call; core.agent.subagents.tasks only re-exports it.
    monkeypatch.setattr(follower_mod, "follow_in_the_room",
                        lambda path, trace, after_the_pause=False:
                        followed.append((trace, after_the_pause)) or True)

    assert subagents.resume_in_the_background(conn, child, db_path=db_path) is True
    assert posted == [(child, False)] and followed == [(child, True)]


def _room_resume_fixture(room, monkeypatch):
    """A parked child resumable against a stubbed room, with the turn wire observed."""
    from core.security import turn as turn_mod

    db_path, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    child = subagents.create_row(conn, parent_run(conn, conversation), "span-1", title="t")
    with conn:
        conn.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = ?", (child,))
    replay_mod.checkpoint(conn, child, subagents.SPEC_CHECKPOINT,
                          {"effort": "standard", "web": False})
    monkeypatch.setattr(replay_mod, "plan_resume",
                        lambda *a, **k: type("Plan", (), {"resumable": True})())
    ended = []
    monkeypatch.setattr(turn_mod, "begin_turn", lambda *a, **k: "cap-1")
    monkeypatch.setattr(turn_mod, "end_turn",
                        lambda trace, **_kwargs: ended.append(trace))
    monkeypatch.setattr(cell_client, "configured", lambda: True)
    monkeypatch.setattr(follower_mod, "follow_in_the_room",
                        lambda *a, **k: True)
    return db_path, conn, child, ended


@pytest.mark.parametrize("failure", [
    pytest.param(http.client.IncompleteRead(partial=b"{}", expected=10),
                 id="incomplete-read"),
    pytest.param(cell_client.CellRefused("the room answered 500 to a resume"),
                 id="cell-refused"),
    pytest.param(ValueError("the room's body would not parse"), id="unparseable-body"),
])
def test_a_resumed_leg_keeps_its_grant_when_the_rooms_answer_may_be_running(
        room, monkeypatch, failure):
    """post_resume failing after an answer (a broken read, a refused body, an unparseable
    body) must NOT end the turn: the leg may already be running on the room."""
    db_path, conn, child, ended = _room_resume_fixture(room, monkeypatch)
    monkeypatch.setattr(cell_client, "post_resume",
                        lambda *a, **k: (_ for _ in ()).throw(failure))
    with pytest.raises(type(failure)):
        subagents.resume_in_the_background(conn, child, db_path=db_path)
    assert ended == [], "the grant must stay live: the room may be running the leg"


def test_a_resumed_leg_ends_its_turn_when_the_room_never_answers(room, monkeypatch):
    """post_resume raising CellUnavailable means no valid HTTP response was read."""
    db_path, conn, child, ended = _room_resume_fixture(room, monkeypatch)
    monkeypatch.setattr(cell_client, "post_resume",
                        lambda *a, **k: (_ for _ in ()).throw(
                            cell_client.CellUnavailable("the room is not answering")))
    with pytest.raises(cell_client.CellUnavailable):
        subagents.resume_in_the_background(conn, child, db_path=db_path)
    assert ended == [child], "no answer means the turn was never taken"


def test_the_next_turn_is_told_what_its_background_tasks_are_doing(room):
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)
    assert subagents.background_line(conn, conversation) == ""
    running = subagents.create_row(conn, parent, "span-1", title="research X")
    parked = subagents.create_row(conn, parent, "span-2", title="book it")
    done = subagents.create_row(conn, parent, "span-3", title="over")
    answered_parent(conn, conversation, parent)
    start = now_ms()
    with conn:
        conn.execute("UPDATE runs SET status = 'running', began_ms = ? WHERE trace_id = ?",
                     (start - 4 * 60_000, running))
        conn.execute("UPDATE runs SET status = 'needs_approval', began_ms = ? "
                     "WHERE trace_id = ?", (start - 12 * 60_000, parked))
        conn.execute("UPDATE runs SET status = 'ok' WHERE trace_id = ?", (done,))
    line = subagents.background_line(conn, conversation, now=start)
    assert line == ("Background: 1 running — 'research X' (4 min); "
                    "1 waiting for you — 'book it' (12 min)")


def test_the_stub_spawns_once_for_the_latest_question_with_a_brief_it_answers_in_words():
    stub = _load_stub()
    asked = [{"role": "user", "content": f"please {stub.SPAWN} the tides at Brighton"}]
    (call,) = stub._tool_call(asked)
    assert call["function"]["name"] == "spawn"
    args = json.loads(call["function"]["arguments"])
    assert args == {"task": f"{stub.SUBAGENT_BRIEF} the tides at Brighton",
                    "title": "the tides at Brighton"}
    assert stub._tool_call([{"role": "user", "content": args["task"]}]) is None
    answered = [*asked, {"role": "assistant", "content": ""},
                {"role": "tool", "tool_call_id": "call-spawn", "content": "{}"}]
    assert stub._tool_call(answered) is None
    later = [*asked, {"role": "assistant", "content": "started"},
             {"role": "user", "content": "and the time?"}]
    assert stub._tool_call(later) is None, "a later question does not spawn the task again"
    # AN EARLIER TOOL CALL IN THE SAME CONVERSATION does not stop a later question spawning:
    # only a result after the question that asked counts.
    worked = [{"role": "user", "content": "check the disk"},
              {"role": "assistant", "content": ""},
              {"role": "tool", "tool_call_id": "call-bash", "content": "ok"},
              {"role": "assistant", "content": "done"},
              {"role": "user", "content": f"now {stub.SPAWN} the tides at Brighton"}]
    (again,) = stub._tool_call(worked)
    assert again["function"]["name"] == "spawn"


class _StubModel:
    """A `ModelClient` answering from the stub provider's own script, in process. `hold`, when
    given, keeps every background task's call waiting until it is set."""

    provider = "ollama-local"

    def __init__(self, stub, calls: list, hold: threading.Event | None = None):
        self.stub = stub
        self.calls = calls
        self.hold = hold

    def chat(self, messages, *, model, tools=None, **_kw):
        from core.inference.model import ChatResult, ToolCall

        self.calls.append({"messages": [dict(m) for m in messages],
                           "tools": [t["function"]["name"] for t in tools or []]})
        if self.hold is not None and "nobody is watching" in str(messages[0].get("content")):
            self.hold.wait(20)
        asked = self.stub._tool_call(messages)
        if asked:
            return ChatResult(text="", model=model, provider=self.provider, tokens_in=10,
                              tokens_out=5, tool_calls=tuple(
                                  ToolCall(id=c["id"], name=c["function"]["name"],
                                           arguments=json.loads(c["function"]["arguments"]))
                                  for c in asked))
        return ChatResult(text=self.stub._answer(model, "stub-bearer-00000", messages),
                          model=model, provider=self.provider, tokens_in=10, tokens_out=5)


@pytest.fixture
def door(tmp_path, monkeypatch):
    """The door on a host, every model call answered by the stub's script in process, every tool call allowed."""
    import urllib.error
    import urllib.request

    from fastapi.testclient import TestClient

    from core.api import create_app
    from core.security.gateway_client import Decision
    from tests.doubles import use_scripted_model

    stub = _load_stub()
    calls: list = []
    hold = threading.Event()
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "spawn-token")
    monkeypatch.setenv("OPENASSIST_WORKSPACE", str(tmp_path / "workspace"))
    monkeypatch.delenv("OPENASSIST_CELL_URL", raising=False)
    (tmp_path / "workspace").mkdir()
    monkeypatch.setattr(slots_mod, "SLOTS", subagents.SubagentSlots(2))
    monkeypatch.setattr(delivery_mod, "_DEFER_POLL_S", 0.02)
    use_scripted_model(monkeypatch, lambda: _StubModel(stub, calls, hold))
    monkeypatch.setattr("core.agent.turn.authorize",
                        lambda **k: Decision("allow", "allowed", "ok"))

    def never_off_the_box(request, *_a, **_k):
        raise urllib.error.URLError("the spawn wall reached the network")

    monkeypatch.setattr(urllib.request, "urlopen", never_off_the_box)
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    runbus._reset_for_tests()
    client = TestClient(create_app(db_path))
    client.headers.update({"Authorization": "Bearer spawn-token"})
    yield client, conn, stub, calls, hold
    hold.set()
    _settled(conn)
    conn.close()


def _settled(conn, timeout_s: float = 15.0) -> None:
    """Every run this door started has ended, a parent's follow-up turn included (`core.agent.subagents.followup`): one left going answers on the NEXT test's scripted model."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        going = [t for t in threading.enumerate() if t.name.startswith(("followup-", "deliver-"))]
        if not going and conn.execute("SELECT 1 FROM runs WHERE status IN ('queued', 'running') LIMIT 1").fetchone() is None:
            return
        time.sleep(0.05)


def _say(client, session: str, text: str) -> str:
    with client.stream("POST", f"/api/v1/sessions/{session}/chat",
                       json={"content": text, "model": "openassist-auto"}) as response:
        assert response.status_code == 200
        return "".join(response.iter_text())


def test_a_chat_turn_that_spawns_gets_its_answer_and_the_report_lands_after_it(door):
    client, conn, stub, calls, hold = door
    # The child's model call waits on `hold` until the turn has answered, so a fast child cannot hand its report to the turn's last call.
    session = client.post("/api/v1/sessions", json={"title": "spawn"}).json()
    frames = _say(client, session["id"], f"{stub.SPAWN} the tides at Brighton")

    parent = conn.execute("SELECT trace_id, status FROM runs WHERE parent_trace_id IS NULL "
                          "AND conversation_id = ?", (session["id"],)).fetchone()
    assert parent["status"] == "ok"
    child = conn.execute("SELECT trace_id, title, depth, source FROM runs "
                         "WHERE parent_trace_id = ?", (parent["trace_id"],)).fetchone()
    assert child is not None, "the turn started no background task"
    assert (child["title"], child["depth"], child["source"]) == (
        "the tides at Brighton", 1, "subagent")
    assert "event: subagent" in frames, "the parent's stream never announced the task"
    assert any(name == "subagent" and payload["subagent"] == child["trace_id"]
               for name, payload in runbus.backlog_of(parent["trace_id"]))

    # THE FOREGROUND ANSWER IS AN ORDINARY TURN: `ok`, no kind, carrying the spawn's result.
    answer = conn.execute("SELECT id, kind, status, content FROM messages WHERE trace_id = ?",
                          (parent["trace_id"],)).fetchone()
    assert answer["kind"] is None and answer["status"] == "ok"
    assert child["trace_id"] in answer["content"]

    hold.set()
    _wait(lambda: conn.execute("SELECT 1 FROM messages WHERE trace_id = ? AND kind = ?",
                               (child["trace_id"], "subagent")).fetchone(),
          what="the report")
    report = conn.execute("SELECT id, kind, status, content FROM messages "
                          "WHERE trace_id = ?", (child["trace_id"],)).fetchall()
    assert [(r["kind"], r["status"]) for r in report] == [("subagent", "ok")]
    assert f"{stub.SUBAGENT_REPORT_MARK} the tides at brighton" in report[0]["content"]
    assert report[0]["id"] > answer["id"], "the report lands after the turn's own answer"

    # WHAT EACH RUN WAS OFFERED, as the model saw it.
    by_run = {}
    for call in calls:
        system = call["messages"][0]["content"]
        by_run.setdefault("background" if "nobody is watching" in system else "chat",
                          set()).update(call["tools"])
    assert "spawn" in by_run["chat"]
    assert "spawn" not in by_run["background"] and "memory_write" not in by_run["background"]


def _turn_calls(calls):
    """The foreground turn's own model calls: not a background run's, not the retrieval rewrite's."""
    return [c for c in calls
            if "nobody is watching" not in str(c["messages"][0]["content"])
            and not str(c["messages"][0]["content"]).startswith("Turn the owner's message")
            and not any(followup_mod.FOLLOWUP_TEXT in str(m.get("content")) for m in c["messages"])]


def test_a_driven_chat_turn_is_offered_spawn(door):
    """`runbus.launch` writes the run's row (`queue_run`) before the turn's tools are read from it."""
    client, _conn, _stub, calls, hold = door
    hold.set()
    session = client.post("/api/v1/sessions", json={"title": "tools"}).json()["id"]
    _say(client, session, "say hello, and keep CODEWORD-TOOLSLINE in your answer")
    chat = _turn_calls(calls)
    assert chat, "the turn made no model call"
    assert "spawn" in chat[0]["tools"], f"the turn's tool list leaves spawn out: {chat[0]['tools']}"


def test_the_next_turn_knows_what_is_running_and_its_own_answer_comes_first(door):
    """A second question asked while the task runs is answered at once, is told the task is running."""
    client, conn, stub, calls, hold = door
    session = client.post("/api/v1/sessions", json={"title": "spawn"}).json()["id"]
    _say(client, session, f"{stub.SPAWN} the tides at Brighton")
    child = conn.execute("SELECT trace_id FROM runs WHERE parent_trace_id IS NOT NULL"
                         ).fetchone()["trace_id"]
    _wait(lambda: conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                               (child,)).fetchone()["status"] == "running",
          what="the task to be running")

    before = len(calls)
    _say(client, session, "and what is the time now")
    second = _turn_calls(calls[before:])
    assert second, "the second turn made no model call"
    asked = second[0]["messages"][-1]["content"]
    assert "Background: 1 running — 'the tides at Brighton'" in asked
    assert "Background:" not in second[0]["messages"][0]["content"]

    hold.set()
    _wait(lambda: conn.execute("SELECT 1 FROM messages WHERE trace_id = ? AND kind = ?",
                               (child, "subagent")).fetchone(), what="the report")
    thread = conn.execute("SELECT role, kind, content FROM messages WHERE session_id = ? "
                          "ORDER BY id", (session,)).fetchall()
    assert [(r["role"], r["kind"]) for r in thread][:5] == [
        ("user", None), ("assistant", None), ("user", None), ("assistant", None),
        ("assistant", "subagent")]
    assert "the time now" in thread[2]["content"]


class _FanOutModel:
    """A scripted model: a chat turn spawns three tasks in ONE message, then joins, then
    answers from what the join returned; a background task answers with a marker line."""

    provider = "ollama-local"
    TITLES = ("alpha", "beta", "gamma")

    def __init__(self, calls: list, hold: threading.Event | None = None):
        self.calls = calls
        self.hold = hold

    def chat(self, messages, *, model, tools=None, **_kw):
        from core.inference.model import ChatResult, ToolCall

        self.calls.append({"messages": [dict(m) for m in messages],
                           "tools": [t["function"]["name"] for t in tools or []]})
        make = lambda **kw: ChatResult(model=model, provider=self.provider,  # noqa: E731
                                       tokens_in=10, tokens_out=5, **kw)
        if "nobody is watching" in str(messages[0].get("content")):
            if self.hold is not None:
                self.hold.wait(20)
            return make(text=f"FOUND-{str(messages[-1].get('content'))[-5:]}")
        # The loop's own context result (`CONTEXT_CALL`, after the question) is not one of this
        # model's calls: since memory states a no-match it rides nearly every turn.
        results = [m for m in messages if m.get("role") == "tool" and m.get("name") != CONTEXT_CALL]
        if not results:
            return make(text="", tool_calls=tuple(
                ToolCall(id=f"call-{t}", name="spawn",
                         arguments={"task": f"look into {t}", "title": t})
                for t in self.TITLES))
        if len(results) == len(self.TITLES):
            return make(text="", tool_calls=(ToolCall(id="call-join", name="join",
                                                      arguments={}),))
        return make(text="all three are in")


def _chat_calls(calls):
    return _turn_calls(calls)


def test_parallel_spawn_then_join_feeds_reports_to_the_turn(door, monkeypatch):
    from tests.doubles import use_scripted_model

    client, conn, _stub, calls, hold = door
    hold.set()
    use_scripted_model(monkeypatch, lambda: _FanOutModel(calls))
    session = client.post("/api/v1/sessions", json={"title": "fan"}).json()["id"]
    _say(client, session, "look into three things at once")

    parent = conn.execute("SELECT trace_id, status FROM runs WHERE parent_trace_id IS NULL "
                          "AND conversation_id = ?", (session,)).fetchone()
    assert parent["status"] == "ok"
    kids = conn.execute("SELECT trace_id, title FROM runs WHERE parent_trace_id = ?",
                        (parent["trace_id"],)).fetchall()
    assert sorted(k["title"] for k in kids) == ["alpha", "beta", "gamma"]

    chat = _chat_calls(calls)
    assert len(chat) == 3, f"the turn made {len(chat)} model calls; spawns, join, answer = 3"
    assert "join" in chat[0]["tools"]
    last_tools = [m for m in chat[-1]["messages"] if m.get("role") == "tool"]
    joined = last_tools[-1]["content"]
    for kid in kids:
        assert kid["title"] in joined and kid["trace_id"] in joined, f"the join's tool result leaves out {kid['title']}"
    assert joined.count("FOUND-") == 3 and "still running" not in joined, (
        f"the join returned {joined.count('FOUND-')} of 3 report bodies: {joined[:600]!r}")
    # delivery still writes each child's row as the record
    _wait(lambda: conn.execute("SELECT COUNT(*) FROM messages WHERE kind = 'subagent'"
                               ).fetchone()[0] == 3, what="three report rows")


class _AnswersAsTheTaskEnds(_FanOutModel):
    """A turn spawns one task and answers without a join, and the task ends while that answer is being written."""

    TITLES = ("alpha",)

    def __init__(self, calls: list, path: str):
        super().__init__(calls)
        self.path = path

    def chat(self, messages, *, model, tools=None, **kw):
        from core.inference.model import ChatResult

        results = [m for m in messages if m.get("role") == "tool" and m.get("name") != CONTEXT_CALL]
        if "nobody is watching" in str(messages[0].get("content")) or not results:
            return super().chat(messages, model=model, tools=tools, **kw)
        self.calls.append({"messages": [dict(m) for m in messages], "tools": []})
        if any(followup_mod.REPORTS_LINE in str(m.get("content")) for m in messages):
            return ChatResult(model=model, provider=self.provider, tokens_in=10, tokens_out=5, text="alpha found it")
        with contextlib.closing(sqlite3.connect(self.path)) as own:
            _wait(lambda: own.execute("SELECT 1 FROM runs WHERE parent_trace_id IS NOT NULL AND status = 'ok'").fetchone(), what="the task to end")
        return ChatResult(model=model, provider=self.provider, tokens_in=10, tokens_out=5, text="alpha is still running")


def test_an_answer_written_as_its_task_ended_is_written_again_with_the_report(door, monkeypatch):
    from tests.doubles import use_scripted_model

    client, conn, _stub, calls, hold = door
    path = conn.execute("PRAGMA database_list").fetchone()[2]
    use_scripted_model(monkeypatch, lambda: _AnswersAsTheTaskEnds(calls, path))
    session = client.post("/api/v1/sessions", json={"title": "fan"}).json()["id"]
    _say(client, session, "look into one thing")

    parent = conn.execute("SELECT trace_id, status, output FROM runs WHERE parent_trace_id IS NULL AND conversation_id = ?", (session,)).fetchone()
    child = conn.execute("SELECT trace_id FROM runs WHERE parent_trace_id = ?", (parent["trace_id"],)).fetchone()["trace_id"]
    last = _chat_calls(calls)[-1]["messages"][-1]["content"]
    assert followup_mod.REPORTS_LINE in last and child in last and "FOUND-" in last
    assert (parent["status"], parent["output"]) == ("ok", "alpha found it")
    assert followup_mod.told(conn, parent["trace_id"]) == {child}
    # TOLD IN THE RUN, so its report starts no follow-up turn once it lands.
    _wait(lambda: conn.execute("SELECT 1 FROM messages WHERE kind = 'subagent'").fetchone(), what="the report row")
    time.sleep(0.3)
    assert conn.execute("SELECT COUNT(*) FROM messages WHERE kind = ?", (followup_mod.FOLLOWUP,)).fetchone()[0] == 0


def test_join_is_not_offered_to_a_task_or_job(room):
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    every = frozenset(tools_mod.tool_names())
    assert "join" in every
    chat = parent_run(conn, conversation)
    assert "join" in subagents.offered(conn, chat)
    for trace in (parent_run(conn, None, source="cli"),
                  parent_run(conn, None, source="job", job="briefing"),
                  parent_run(conn, conversation, source="openai")):
        assert "join" not in subagents.offered(conn, trace), trace
    child = subagents.create_row(conn, chat, "span-1", title="t", task="x")
    assert "join" not in subagents.offered(conn, child)


def test_join_with_foreign_trace_ids_is_refused(room, chained):
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    mine, other = parent_run(conn, conversation), parent_run(conn, conversation)
    foreign = subagents.create_row(conn, other, "span-1", title="not mine", task="x")
    result = tools_mod.perform("join", {"tasks": [foreign]}, conn=conn, ns="memory", cwd=None,
                               trace_id=mine, span_id="span-join", wall_s=5)
    assert foreign in result.text and "not a background task" in result.text
    assert result.reason, "a refused join is recorded as a failure, with a reason"
    assert "not mine" not in result.text, "another run's report must not be read"


def test_join_with_no_tasks_says_so(room):
    _db, conn, _script = room
    parent = parent_run(conn, sessions_mod.create(conn, title="c").id)
    result = tools_mod.perform("join", {}, conn=conn, ns="memory", cwd=None,
                               trace_id=parent, span_id="span-join", wall_s=5)
    assert "no background tasks were started in this turn" in result.text
    assert not result.reason, f"an empty join is an answer, not an error: {result.reason!r}"


def test_join_leaves_the_turn_time_to_answer(door, monkeypatch):
    """Children that outlast the turn's wall must not take the answer call with them."""
    from tests.doubles import use_scripted_model

    client, conn, _stub, calls, hold = door
    hold.clear()
    monkeypatch.setattr(dial_mod.Dial, "interactive_caps",
                        lambda self: {"max_wall_clock_s": 4.0})
    use_scripted_model(monkeypatch, lambda: _FanOutModel(calls, hold))
    session = client.post("/api/v1/sessions", json={"title": "fan"}).json()["id"]
    try:
        _say(client, session, "look into three things at once")
    finally:
        hold.set()
    parent = conn.execute("SELECT trace_id, status FROM runs WHERE parent_trace_id IS NULL "
                          "AND conversation_id = ?", (session,)).fetchone()
    assert parent["status"] == "ok", f"the turn ended {parent['status']}, not ok"
    chat = _chat_calls(calls)
    assert len(chat) == 3, f"the answer call was not made: {len(chat)} chat calls"
    joined = [m for m in chat[-1]["messages"] if m.get("role") == "tool"][-1]["content"]
    assert joined.count("still running") == 3, f"join result: {joined[:600]!r}"
