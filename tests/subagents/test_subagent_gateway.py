"""A background task at the guard: its calls say whose task they are."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from core.agent import gate as loopgate
from core.agent import toolbox as tools_mod
from core.runs.record import ToolResult
from core.runs import cancel as cancel_mod
from core.config import routing as dial_mod
from core.agent.loop import runbus
from core.runs import subagent_rows
from core.agent.subagents import tasks as subagents
from core.agent.subagents import slots as slots_mod
from core.agent.loop.outcome import RunOutcome, RunRequest
from core.security import approvals as approvals_store
from core.security import gateway_client
from core.security.gateway_client import Decision, Run
from core.sessions import store as sessions_mod
from core.types import Caps, Context, Task, new_id, now_ms
from tests.doubles import use_page_reader
from tests.subagents.test_subagents import room  # noqa: F401

CHAIN = (("ollama-local", "qwen2.5:7b-instruct"),)
SPAN = "toolu_spawn"

pytestmark = pytest.mark.usefixtures("host_lane")


@pytest.fixture(autouse=True)
def _a_bearer_to_send(monkeypatch):
    """This file is about what `run_through_the_gateway` sends — lineage, declared tools."""
    monkeypatch.setattr(gateway_client, "_bearer", lambda: "a-bearer-not-a-real-secret")


@pytest.fixture
def chained(monkeypatch):
    monkeypatch.setattr(dial_mod.Dial, "model_chain", lambda self, role: CHAIN)


@pytest.fixture
def released(monkeypatch):
    """Every release the room asks the gateway for, by its keys."""
    asked: list[list[str]] = []

    def release(keys, timeout_s=5.0):
        asked.append(list(keys))
        return len(asked[-1]), ""

    monkeypatch.setattr(gateway_client, "release_grants", release)
    return asked


def _parent(conn, conversation: str | None = None, status: str = "running") -> str:
    trace = new_id()
    runbus.queue_run(conn, RunRequest(text="the question", trace_id=trace, source="chat"),
                     trace, conversation_id=conversation)
    with conn:
        conn.execute("UPDATE runs SET status = ? WHERE trace_id = ?", (status, trace))
    return trace


def _task(conn, *, span: str | None = SPAN, status: str = "running",
          conversation: str | None = None) -> tuple[str, str]:
    """A parent turn and one background task it started under `span`, moved to `status`."""
    parent = _parent(conn, conversation)
    child = subagents.create_row(conn, parent, span, title="Research X")
    with conn:
        conn.execute("UPDATE runs SET status = ? WHERE trace_id = ?", (status, child))
    return parent, child


def _web_key(parent: str, span: str = SPAN) -> str:
    return f"sub:{parent}:{span}"


def test_lineage_names_the_parent_its_spawn_span_and_the_depth_for_a_task_only(room):
    _db, conn, _script = room
    parent, child = _task(conn)
    assert subagents.lineage_of(conn, child) == {
        "parent_trace_id": parent, "parent_span_id": SPAN, "depth": 1}
    # A turn nobody started, a trace with no row, no trace and no connection say nothing, so
    # a foreground call is the bytes it always was.
    assert subagents.lineage_of(conn, parent) == {}
    assert subagents.lineage_of(conn, "no-such-run") == {}
    assert subagents.lineage_of(conn, "") == {}
    assert subagents.lineage_of(None, child) == {}


def test_a_database_behind_the_parent_link_has_no_lineage(room, monkeypatch):
    """The room never migrates, so it can meet a database without the columns; every run on one is a foreground run."""
    _db, conn, _script = room
    _parent_trace, child = _task(conn)
    # `lineage_of` lives in core.agent.subagents.slots and reads its own `schema_ready` import;
    # core.agent.subagents.tasks only re-exports the name.
    monkeypatch.setattr(slots_mod, "schema_ready", lambda _conn: False)
    assert subagents.lineage_of(conn, child) == {}


class _Call:
    def __init__(self, name: str, arguments: dict, id: str = "c1") -> None:
        self.name, self.arguments, self.id = name, arguments, id


@pytest.fixture
def asked(monkeypatch):
    """What `authorize` and the gateway's one round trip were each handed."""
    seen: dict[str, list] = {"authorize": [], "gateway": []}

    def authorize(**kwargs):
        seen["authorize"].append(kwargs)
        return Decision("allow", "allowed", "ok")

    def gateway(name, arguments, **kwargs):
        seen["gateway"].append((name, kwargs))
        return Run(decision=Decision("deny", "tool-denied", "nothing arranged"), ran=False), None

    monkeypatch.setattr(tools_mod, "run_through_the_gateway", gateway)
    seen["authorize_fn"] = authorize
    return seen


def _decide(conn, trace: str, call, asked, offered=None):
    return loopgate.decide(
        call, conn=conn, task=Task(prompt="x", ns="memory"), ctx=Context(trace_id=trace),
        workdir=Path("/tmp"), decided={}, done={}, wall_s=30.0,
        authorize=asked["authorize_fn"], offered=offered)


def test_a_tasks_call_to_the_ordinary_gate_says_whose_task_it_is(room, asked):
    _db, conn, _script = room
    parent, child = _task(conn)
    offered = subagents.offered(conn, child)
    _decide(conn, child, _Call("bash", {"command": "ls"}), asked, offered=offered)
    sent = asked["authorize"][-1]
    assert (sent["parent_trace_id"], sent["parent_span_id"], sent["depth"]) == (
        parent, SPAN, 1)
    # THE OFFERED SET GOES WITH IT, so the guard enforces and audits what the room offers
    # rather than it merely being un-offered.
    assert sent["declared_tools"] == sorted(offered)
    assert "spawn" not in sent["declared_tools"]
    assert "memory_write" not in sent["declared_tools"]


def test_a_foreground_call_carries_no_lineage_and_no_declared_tools(room, asked):
    """Nothing changes for the turn the owner is watching."""
    _db, conn, _script = room
    parent, _child = _task(conn)
    _decide(conn, parent, _Call("bash", {"command": "ls"}), asked,
            offered=subagents.offered(conn, parent))
    sent = asked["authorize"][-1]
    for key in ("parent_trace_id", "parent_span_id", "depth", "declared_tools"):
        assert key not in sent, f"a foreground call sent {key}"


def test_a_tool_outside_the_registry_is_declared_as_the_room_offers_it(room, asked):
    """An MCP tool and `recall_output` are not the registry's, and the offered set does not hold them back."""
    _db, conn, _script = room
    _parent_trace, child = _task(conn)
    offered = subagents.offered(conn, child)
    _decide(conn, child, _Call("mcp__time__get_current_time", {}), asked, offered=offered)
    sent = asked["authorize"][-1]
    assert "mcp__time__get_current_time" in sent["declared_tools"]
    assert set(sent["declared_tools"]) - {"mcp__time__get_current_time"} == set(offered)


@pytest.mark.parametrize("tool,args", [("web_search", {"query": "X"}),
                                       ("web_fetch", {"url": "https://example.com/"})])
def test_a_tasks_web_call_carries_its_lineage_through_the_one_round_trip(room, asked, tool,
                                                                          args):
    """WITHOUT THIS THE WEB GRANT IS NEVER FOUND: the guard looks it up under the parent and span the call names."""
    _db, conn, _script = room
    parent, child = _task(conn)
    offered = subagents.offered(conn, child)
    _decide(conn, child, _Call(tool, args), asked, offered=offered)
    name, sent = asked["gateway"][-1]
    assert name == tool
    assert sent["lineage"] == {"parent_trace_id": parent, "parent_span_id": SPAN, "depth": 1}
    assert sent["declared_tools"] == sorted(offered)


@pytest.fixture
def executed(monkeypatch):
    """Every tool the room performed, by name, answered without touching anything."""
    ran: list[str] = []

    def perform(name, arguments, **kwargs):
        ran.append(name)
        return ToolResult(f"{name} read")

    monkeypatch.setattr(tools_mod, "perform", perform)
    return ran


def test_a_grouped_read_outside_the_offered_set_is_neither_asked_about_nor_run(
        room, monkeypatch, executed):
    """READS FROM ONE TURN ARE DECIDED TOGETHER BEFORE `decide` SEES ANY OF THEM (`loopreads.gate_the_group`)."""
    from tests.agent.test_loop import drive, turn

    _db, conn, _script = room
    _parent_trace, child = _task(conn)
    adapter, authorised = _loop(conn, monkeypatch, turn(
        "", ("r1", "memory_search", {"query": "boat"}), ("r2", "memory_read", {"path": "a.md"})),
        turn("done"))
    adapter.offered = subagents.offered(conn, child) - {"memory_search"}
    events = drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id=child), Caps())
    assert "memory_search" not in executed, "a read the task was not offered ran in a group"
    assert [k["tool"] for k in authorised] == ["memory_read"], (
        "the guard was asked about a tool this process would refuse whatever it said")
    refused = [e for e in events if getattr(e, "tool", None) == "memory_search"]
    assert refused and all(e.allowed == 0 for e in refused)


def test_a_tasks_grouped_reads_tell_the_guard_whose_task_they_are(room, monkeypatch, executed):
    """The group asks the guard once per call, and those are the calls' only decisions."""
    from tests.agent.test_loop import drive, turn

    _db, conn, _script = room
    parent, child = _task(conn)
    adapter, authorised = _loop(conn, monkeypatch, turn(
        "", ("r1", "memory_read", {"path": "a.md"}), ("r2", "memory_search", {"query": "a"})),
        turn("done"))
    adapter.offered = subagents.offered(conn, child)
    drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id=child), Caps())
    assert sorted(executed) == ["memory_read", "memory_search"]
    assert [k["tool"] for k in authorised] == ["memory_read", "memory_search"]
    for sent in authorised:
        assert (sent["parent_trace_id"], sent["parent_span_id"], sent["depth"]) == (
            parent, SPAN, 1)
        assert sent["declared_tools"] == sorted(adapter.offered)


def test_a_foreground_turns_grouped_reads_are_the_bytes_they_always_were(room, monkeypatch,
                                                                         executed):
    from tests.agent.test_loop import drive, turn

    _db, conn, _script = room
    parent = _parent(conn)
    adapter, authorised = _loop(conn, monkeypatch, turn(
        "", ("r1", "memory_read", {"path": "a.md"}), ("r2", "system_state", {})),
        turn("done"))
    adapter.offered = subagents.offered(conn, parent)
    drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id=parent), Caps())
    assert sorted(executed) == ["memory_read", "system_state"]
    for sent in authorised:
        for key in ("parent_trace_id", "parent_span_id", "depth", "declared_tools"):
            assert key not in sent, f"a foreground grouped read sent {key}"


def test_a_tasks_resumed_call_re_presents_its_lineage_to_the_guard(room, monkeypatch):
    monkeypatch.setenv("OPENASSIST_SANDBOX_DRIVER", "host")  # the host lane is opt-in
    monkeypatch.setattr("core.sandbox.registry.in_container", lambda: False)
    _db, conn, _script = room
    parent, child = _task(conn)
    sent: list[dict] = []

    def authorize(**kwargs):
        sent.append(kwargs)
        return Decision("allow", "approved", "ok")

    refused = loopgate.guard_refuses_the_resume(
        {"span_id": "held", "tool": "bash", "arguments": {"command": "ls"}}, None,
        ns="memory", workdir=Path("/tmp"), trace_id=child, authorize=authorize, conn=conn)
    assert refused is None
    assert (sent[-1]["parent_trace_id"], sent[-1]["parent_span_id"], sent[-1]["depth"]) == (
        parent, SPAN, 1)
    assert sent[-1]["declared_tools"] == sorted(subagents.offered(conn, child))


def test_a_tasks_resumed_web_call_carries_its_lineage_through_the_round_trip(room,
                                                                              monkeypatch):
    _db, conn, _script = room
    parent, child = _task(conn)
    seen: list[dict] = []

    def gateway(name, arguments, **kwargs):
        seen.append(kwargs)
        return Run(decision=Decision("allow", "approved", "ok"), ran=True, body="x"), "x"

    monkeypatch.setattr(tools_mod, "run_through_the_gateway", gateway)
    said = loopgate.perform_through_the_guard(
        {"span_id": "held", "tool": "web_search", "arguments": {"query": "X"}}, None,
        ns="memory", workdir=Path("/tmp"), trace_id=child, conn=conn)
    assert said == ToolResult("x")
    assert seen[-1]["lineage"] == {"parent_trace_id": parent, "parent_span_id": SPAN,
                                   "depth": 1}


@pytest.mark.parametrize("tool,args", [("web_search", {"query": "X"}),
                                       ("web_fetch", {"url": "https://example.com/", "prompt": "what is here?"})])
def test_the_lineage_reaches_the_execute_body_for_both_web_tools(monkeypatch, tool, args):
    use_page_reader(monkeypatch)
    posted: list[tuple[str, dict]] = []

    def post(path, body, timeout_s, **_kwargs):
        posted.append((path, body))
        return {"decision": "deny", "rule": "tool-denied", "reason": "no", "ran": False}

    monkeypatch.setattr(gateway_client, "_post", post)
    ran, rendered = tools_mod.run_through_the_gateway(
        tool, args, ns="memory", cwd=Path("/tmp"), wall_s=10.0, trace_id="t-child",
        span_id="s-1", lineage={"parent_trace_id": "t-parent", "parent_span_id": SPAN,
                                "depth": 1},
        declared_tools=["web_fetch", "web_search"])
    assert rendered is None and ran.decision.decision == "deny"
    path, body = posted[-1]
    assert path == "/execute"
    assert (body["parent_trace_id"], body["parent_span_id"], body["depth"]) == (
        "t-parent", SPAN, 1)
    assert body["declared_tools"] == ["web_fetch", "web_search"]


def test_a_call_with_no_lineage_is_the_bytes_it_always_was(monkeypatch):
    posted: list[dict] = []
    monkeypatch.setattr(gateway_client, "_post",
                        lambda path, body, timeout_s, **_kwargs: posted.append(body) or {
                            "decision": "deny", "rule": "r", "reason": "", "ran": False})
    tools_mod.run_through_the_gateway("web_search", {"query": "X"}, ns="memory",
                                      cwd=Path("/tmp"), wall_s=10.0, trace_id="t",
                                      span_id="s")
    for key in ("parent_trace_id", "parent_span_id", "depth", "declared_tools"):
        assert key not in posted[-1]


def test_spawn_is_decided_on_authorize_and_never_performed_by_the_gateway(room, asked):
    """The web card is raised on `/authorize` for the spawn call itself."""
    _db, conn, _script = room
    parent = _parent(conn)
    assert "spawn" not in tools_mod.PERFORMED_BY_THE_GATEWAY
    _decide(conn, parent, _Call("spawn", {"task": "t", "title": "T", "web": True}, id=SPAN),
            asked)
    assert asked["gateway"] == []
    assert asked["authorize"][-1]["tool"] == "spawn"
    assert asked["authorize"][-1]["span_id"] == SPAN


def _loop(conn, monkeypatch, *turns):
    from core.agent.turn import AgentLoop
    from tests.agent.test_loop import ScriptedClient

    here = Path(conn.execute("PRAGMA database_list").fetchone()[2]).parent
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(here / "memory"))
    authorised: list[dict] = []

    def authorize(**kwargs):
        authorised.append(kwargs)
        return Decision("allow", "allowed", "ok")

    monkeypatch.setattr("core.agent.turn.authorize", authorize)
    return AgentLoop(conn, client=ScriptedClient(*turns)), authorised


def test_the_task_hangs_off_the_span_its_spawn_was_authorised_under(room, chained, released,
                                                                    monkeypatch):
    """THE GRANT KEY IS `sub:<parent trace>:<spawn span>`."""
    from tests.agent.test_loop import drive, turn

    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    adapter, authorised = _loop(conn, monkeypatch, turn(
        "", (SPAN, "spawn", {"task": "find X", "title": "Research X"})), turn("started"))
    drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id=parent), Caps())
    spawn = next(k for k in authorised if k["tool"] == "spawn")
    row = conn.execute("SELECT parent_span_id FROM runs WHERE parent_trace_id = ?",
                       (parent,)).fetchone()
    assert row is not None, "the spawn started no task"
    assert row["parent_span_id"] == spawn["span_id"] == SPAN


def test_a_spawn_resumed_from_its_web_card_hangs_off_the_span_that_was_tapped(
        room, chained, released, monkeypatch):
    """The path the web grant is actually written on: the parent parks on the card."""
    from tests.agent.test_loop import drive, turn

    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    adapter, authorised = _loop(conn, monkeypatch, turn("started"))
    adapter.messages = [{"role": "user", "content": "x"}]
    adapter.approved_call = {"span_id": SPAN, "tool": "spawn",
                             "arguments": {"task": "find X", "title": "Research X",
                                           "web": True}}
    drive(adapter, Task(prompt="x", ns="memory"), Context(trace_id=parent), Caps())
    tapped = next(k for k in authorised if k["tool"] == "spawn")
    row = conn.execute("SELECT parent_span_id FROM runs WHERE parent_trace_id = ?",
                       (parent,)).fetchone()
    assert row is not None, "the approved spawn started no task"
    assert row["parent_span_id"] == tapped["span_id"] == SPAN


def test_a_terminal_leg_releases_its_web_grant_and_its_own(room, released):
    _db, conn, _script = room
    parent, child = _task(conn, status="ok")
    subagents.deliver_leg(conn, RunOutcome(child, "ok", "the report"))
    assert released == [[_web_key(parent), child]]


@pytest.mark.parametrize("status", ["needs_approval", "needs_spec", "queued", "running"])
def test_a_leg_that_parks_or_has_not_ended_keeps_its_grants(room, released, status):
    """A parked task comes back when its card is decided, maybe after lunch."""
    _db, conn, _script = room
    _parent_trace, child = _task(conn, status=status)
    subagents.deliver_leg(conn, RunOutcome(child, status, ""))
    assert released == []


def test_a_foreground_run_releases_nothing_here(room, released):
    _db, conn, _script = room
    parent = _parent(conn, status="ok")
    subagents.deliver_leg(conn, RunOutcome(parent, "ok", "the answer"))
    assert subagents.release_grants_of(conn, parent) == []
    assert released == []


def test_a_task_with_no_spawn_span_releases_only_its_own_grants(room, released):
    """The web key needs both halves; `sub:<parent>:` is not a key, and a prefix of every other task's."""
    _db, conn, _script = room
    _parent_trace, child = _task(conn, span=None, status="ok")
    subagents.release_grants_of(conn, child)
    assert released == [[child]]


def test_the_web_key_is_kept_while_another_task_under_that_spawn_is_open(room, released):
    """One spawn starts one task — until a stuck light task is re-run under it."""
    _db, conn, _script = room
    parent, first = _task(conn, status="error")
    again = subagents.create_row(conn, parent, SPAN, title="Research X")
    subagents.release_grants_of(conn, first)
    assert released == [[first]], "the web key went while the re-run still needed it"
    with conn:
        conn.execute("UPDATE runs SET status = 'ok' WHERE trace_id = ?", (again,))
    subagents.release_grants_of(conn, again)
    assert released[-1] == [_web_key(parent), again]


def test_the_web_key_is_kept_for_a_leg_about_to_be_escalated(room, released, monkeypatch):
    from core.agent.subagents import escalate as subagentescalate

    _db, conn, _script = room
    _parent_trace, child = _task(conn, status="budget_exceeded")
    monkeypatch.setattr(subagentescalate, "should_escalate",
                        lambda _conn, _trace: (True, "light stuck, retrying on chat"))
    subagents.release_grants_of(conn, child)
    assert released == [[child]]


def test_a_release_that_fails_is_logged_and_never_raises(room, monkeypatch, caplog):
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent, child = _task(conn, status="ok", conversation=conversation)
    with conn:
        conn.execute("UPDATE runs SET status = 'ok', ended_ts = ? WHERE trace_id = ?",
                     (now_ms(), parent))
    sessions_mod.append(conn, conversation, "assistant", "the answer", trace_id=parent,
                        status="ok")
    monkeypatch.setattr(gateway_client, "release_grants",
                        lambda keys, timeout_s=5.0: (0, "gateway unreachable"))
    with caplog.at_level(logging.WARNING, logger="core.agent.subagents.tasks"):
        assert subagents.deliver_leg(conn, RunOutcome(child, "ok", "the report")) == {
            "delivered": True}, "a release that failed held back the report"
    assert "gateway unreachable" in caplog.text

    def boom(keys, timeout_s=5.0):
        raise RuntimeError("the wire broke")

    monkeypatch.setattr(gateway_client, "release_grants", boom)
    assert subagents.release_grants_of(conn, child)


def _parked_task(conn, *, conversation: str | None = None) -> tuple[str, str, int]:
    """A task parked on a card, its checkpoint and its pending card."""
    parent, child = _task(conn, status="needs_approval", conversation=conversation)
    with conn:
        conn.execute("UPDATE runs SET ended_ts = ? WHERE trace_id = ?", (now_ms(), child))
        card = conn.execute(
            "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
            "input_digest) VALUES (?,?,?,?,?,?,?,?)",
            (child, "held", "memory", "web_search", "private-data", "held",
             now_ms(), "X")).lastrowid
    return parent, child, card


def test_a_parked_task_denied_closed_releases_its_grants(room, released):
    _db, conn, _script = room
    parent, child, card = _parked_task(conn)
    with conn:
        conn.execute("UPDATE approvals SET decided_at = ?, decision = 'denied' WHERE id = ?",
                     (now_ms(), card))
    assert approvals_store.close_denied_run(conn, card) == child
    assert released == [[_web_key(parent), child]]


def test_a_parked_task_whose_card_expired_releases_its_grants(room, released):
    _db, conn, _script = room
    parent, child, card = _parked_task(conn)
    later = now_ms() + approvals_store.EXPIRE_AFTER_MS + 60_000
    assert card in approvals_store.expire_stale(conn, now=later)
    assert released == [[_web_key(parent), child]]


def test_a_parked_task_stopped_releases_its_grants(room, released):
    _db, conn, _script = room
    parent, child, _card = _parked_task(conn)
    cancel_mod.request(conn, child, by="owner")
    assert conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                        (child,)).fetchone()["status"] == cancel_mod.STATUS
    assert released == [[_web_key(parent), child]]


def test_a_parked_foreground_run_closed_releases_nothing(room, released):
    _db, conn, _script = room
    trace = _parent(conn, status="needs_approval")
    assert approvals_store.close_paused_run(conn, trace, "closed", "refused") == trace
    assert released == []


def test_a_tasks_card_carries_its_title_and_parent_and_a_turns_carries_neither(room):
    _db, conn, _script = room
    parent, child, card = _parked_task(conn)
    turn = _parent(conn, status="needs_approval")
    with conn:
        other = conn.execute(
            "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
            "input_digest) VALUES (?,?,?,?,?,?,?,?)",
            (turn, "held", "memory", "bash", "irreversible-needs-approval", "held",
             now_ms(), "ls")).lastrowid
    rows = {row["id"]: row for row in approvals_store.pending_approvals(conn)}
    assert (rows[card]["run_title"], rows[card]["parent_trace_id"]) == ("Research X", parent)
    assert (rows[other]["run_title"], rows[other]["parent_trace_id"]) == (None, None)


def test_a_card_on_a_database_behind_the_parent_link_still_serves(room, monkeypatch):
    _db, conn, _script = room
    _parent_trace, _child, card = _parked_task(conn)
    # `approvals.pending_approvals` reads `schema_ready` from `core.runs.subagent_rows`
    # directly now (never from `core.agent.subagents.tasks`, which only re-exports it) — patching
    # the re-export would not touch the name approvals actually calls.
    monkeypatch.setattr(subagent_rows, "schema_ready", lambda _conn: False)
    rows = {row["id"]: row for row in approvals_store.pending_approvals(conn)}
    assert (rows[card]["run_title"], rows[card]["parent_trace_id"]) == (None, None)


def test_a_decided_tasks_card_still_says_whose_it_was(room):
    """The history is the same row shape as the queue (`decided_approvals`)."""
    _db, conn, _script = room
    parent, _child, card = _parked_task(conn)
    turn = _parent(conn, status="needs_approval")
    with conn:
        other = conn.execute(
            "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
            "input_digest) VALUES (?,?,?,?,?,?,?,?)",
            (turn, "held", "memory", "bash", "irreversible-needs-approval", "held",
             now_ms(), "ls")).lastrowid
        conn.execute("UPDATE approvals SET decided_at = ?, decision = 'approved' "
                     "WHERE id IN (?, ?)", (now_ms(), card, other))
    rows = {row["id"]: row for row in approvals_store.decided_approvals(conn)[0]}
    assert (rows[card]["run_title"], rows[card]["parent_trace_id"]) == ("Research X", parent)
    assert (rows[other]["run_title"], rows[other]["parent_trace_id"]) == (None, None)
