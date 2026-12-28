"""A light background task's route, and its one visible retry on the chat chain when it sticks."""

from __future__ import annotations

import json
import logging
import sqlite3

import pytest

from core.db.events import SqliteEventSink
from core.runs import cancel as cancel_mod
from core.config import routing as dial_mod
from core.agent.loop import replay as replay_mod
from core.agent.loop import runbus
from core.agent.subagents import delivery as delivery_mod
from core.agent.subagents import escalate as escalate_mod
from core.agent.subagents import follower as follower_mod
from core.agent.subagents import retry as retry_mod
from core.agent.subagents import route as subagentroute
from core.agent.subagents import slots as slots_mod
from core.agent.subagents import tasks as subagents
from core.agent.loop.outcome import RunOutcome, RunRequest
from core.sessions import store as sessions_mod
from core.types import Caps, Event, new_id, now_ms
from tests.subagents.test_subagents import _wait, room  # noqa: F401
from tests.doubles import fresh_db

LIGHT = (("ollama-local", "small"),)
CHAT = (("openai", "gpt-4o"), ("ollama-local", "big"))
TASK = "find the boat's name"
TITLE = "boat name"
RETRYING = "— retrying once on your chat models"


class _Dial:
    """Just enough of `Dial`: the two chains a subagent's route and its retry read."""

    def __init__(self, light=LIGHT, chat=CHAT):
        self.light, self.chat = tuple(light), tuple(chat)

    def model_chain(self, role: str):
        if role == "background":
            return self.light
        if role == "utility":
            return ()
        return self.chat


@pytest.fixture
def chains(monkeypatch):
    dial = _Dial()
    monkeypatch.setattr(dial_mod, "current", lambda: dial)
    return dial


def _parent(conn, conversation: str | None, *, status: str = "running") -> str:
    trace = new_id()
    runbus.queue_run(conn, RunRequest(text="the question", trace_id=trace, source="chat"),
                     trace, conversation_id=conversation)
    with conn:
        conn.execute("UPDATE runs SET status = ? WHERE trace_id = ?", (status, trace))
    return trace


def _answered(conn, conversation: str, parent: str) -> None:
    with conn:
        conn.execute("UPDATE runs SET status = 'ok', ended_ts = ? WHERE trace_id = ?",
                     (now_ms(), parent))
    sessions_mod.append(conn, conversation, "assistant", "the answer", trace_id=parent,
                        status="ok")


def _over(conn, parent: str) -> None:
    """The turn that started the task has answered — a spawn could not start another now."""
    with conn:
        conn.execute("UPDATE runs SET status = 'ok', ended_ts = ? WHERE trace_id = ?",
                     (now_ms(), parent))


def _stuck(conn, parent: str, *, span: str = "span-spawn", status: str = "budget_exceeded",
           effort: str = "light", output: str = "I found two candidate names so far",
           web: bool = True) -> str:
    """A spawned task that ran and ended `status`, the way its worker leaves the row."""
    child = subagents.create_row(conn, parent, span, title=TITLE, effort=effort,
                                 route_why="effort=light → background models", task=TASK)
    replay_mod.checkpoint(conn, child, subagents.SPEC_CHECKPOINT,
                          {"effort": effort, "web": web})
    sink = SqliteEventSink(conn)
    sink.start_run(child, "compiled task", "work", "auto", "fake", Caps(), now_ms(),
                   raw_prompt=subagents.BRIEF_FRAME.format(title=TITLE, task=TASK),
                   source="subagent")
    sink.finish_run(child, status, now_ms(), output)
    conn.execute("UPDATE runs SET began_ms = ? WHERE trace_id = ?", (now_ms(), child))
    return child


@pytest.fixture
def launched(monkeypatch):
    """Record the retry's launch instead of running it: the CAS and the words are under test."""
    seen: list[tuple[str, RunRequest]] = []
    # `escalate_if_stuck` calls this as a bare name within its own module (core.agent.subagents
    # .retry); core.agent.subagents.tasks never saw this private name to re-export it.
    monkeypatch.setattr(retry_mod, "_launch_escalation",
                        lambda conn, child, request, conversation: seen.append((child, request)))
    return seen


def _family(conn, parent: str) -> list[sqlite3.Row]:
    return conn.execute("SELECT * FROM runs WHERE parent_trace_id = ? ORDER BY rowid",
                        (parent,)).fetchall()


def test_light_effort_answers_on_models_light_when_it_is_set():
    light = subagents.SubagentSpec(task="t", title="t", effort="light")
    standard = subagents.SubagentSpec(task="t", title="t", effort="standard")

    assert subagentroute.resolve(light, None, dial=_Dial()) == subagentroute.SubagentRoute(
        "background", "effort=light → background models")
    assert subagentroute.resolve(light, None, dial=_Dial(light=())) == \
        subagentroute.SubagentRoute("chat", "effort=light → chat chain (no background model set)")
    assert subagentroute.resolve(standard, None, dial=_Dial()) == subagentroute.SubagentRoute(
        "chat", "effort=standard → chat chain")


def test_the_route_reads_the_dial_as_it_stands_when_handed_none(chains):
    light = subagents.SubagentSpec(task="t", title="t", effort="light")
    assert subagentroute.resolve(light, None).role == "background"
    chains.light = ()
    assert subagentroute.resolve(light, None).role == "chat", "unset now means the chat chain"


def test_the_light_role_is_the_light_chain_the_run_is_dispatched_over():
    from core.agent.loop import run as run_mod

    dial = dial_mod.Dial({"models": {"chain": ["openai/gpt-4o"],
                                     "background": ["ollama-local/small"]}})
    assert run_mod._role_chain(dial, RunRequest(text="t", role="background")).members == LIGHT
    assert run_mod._role_chain(dial, RunRequest(text="t", role="chat")).members == (("openai", "gpt-4o"),)
    assert "background" in dial_mod.Dial.ROLES


def test_a_light_spawn_names_the_light_model_and_runs_on_the_light_role(room, chains,
                                                                       monkeypatch):
    db_path, conn, _script = room
    asked: list = []
    monkeypatch.setattr(runbus, "launch", lambda path, request, **kw: asked.append(request))
    parent = _parent(conn, sessions_mod.create(conn, title="c").id)

    body = json.loads(subagents.spawn(conn, {"task": TASK, "title": TITLE, "effort": "light"},
                                      trace_id=parent, span_id="span-spawn"))
    assert (body["model"], body["why"]) == ("ollama-local/small", "effort=light → background models")
    assert asked[-1].role == "background"

    chains.light = ()
    body = json.loads(subagents.spawn(conn, {"task": TASK, "title": TITLE, "effort": "light"},
                                      trace_id=parent, span_id="span-2"))
    assert (body["model"], body["why"]) == (
        "openai/gpt-4o", "effort=light → chat chain (no background model set)")
    assert asked[-1].role == "chat"
    assert all(request.allow_cloud is False for request in asked), "a route never widens reach"


def test_a_stuck_light_task_is_retried_once_as_a_sibling_on_the_chat_chain(room, chains,
                                                                           launched):
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _stuck(conn, parent)
    _answered(conn, conversation, parent)

    line = subagents.escalate_if_stuck(conn, child)

    assert line == f"stuck: ran out of budget on ollama-local/small {RETRYING}"
    family = _family(conn, parent)
    assert [row["trace_id"] for row in family][0] == child and len(family) == 2
    retry = family[1]
    assert retry["escalated_from"] == child
    assert (retry["parent_trace_id"], retry["parent_span_id"], retry["depth"]) == (
        parent, "span-spawn", 1)
    assert (retry["title"], retry["effort"], retry["status"]) == (TITLE, "standard", "queued")
    assert retry["conversation_id"] == conversation
    assert retry["route_why"] == "retry of a stuck effort=light task → chat chain"
    assert retry["task"].startswith(TASK)
    assert "I found two candidate names so far" in retry["task"]
    assert replay_mod.last_checkpoint(conn, retry["trace_id"], subagents.SPEC_CHECKPOINT) == {
        "effort": "standard", "web": True}

    [(launched_id, request)] = launched
    assert launched_id == retry["trace_id"]
    assert request.role == "chat" and request.trace_id == retry["trace_id"]
    assert request.allow_cloud is False, "the parent's reach, never wider"
    assert request.text.startswith(subagents.BRIEF_FRAME.format(title=TITLE, task=TASK))
    assert "lighter model" in request.text and request.unattended is False


def test_the_retry_happens_after_the_turn_that_started_it_is_over(room, chains, launched):
    """The ordinary spawn CAS wants a running parent; the retry's does not."""
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _stuck(conn, parent)
    _answered(conn, conversation, parent)

    with pytest.raises(subagents.SpawnRefused):
        subagents.create_row(conn, parent, "span-late", title="late")
    assert subagents.escalate_if_stuck(conn, child).endswith(RETRYING)
    assert len(launched) == 1


def test_it_is_retried_once_and_a_retry_is_never_retried(room, chains, launched):
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _stuck(conn, parent)
    _over(conn, parent)

    assert subagents.escalate_if_stuck(conn, child).endswith(RETRYING)
    assert subagents.escalate_if_stuck(conn, child).endswith(RETRYING), 'asked again, the answer is the same retry'
    assert len(_family(conn, parent)) == 2 and len(launched) == 1
    with pytest.raises(subagents.SpawnRefused, match="already retried once"):
        subagents.create_escalation_row(conn, child, task="again", route_why="x")

    retry = subagents.escalated_to(conn, child)
    # THE RETRY STUCK TOO, and even dressed as a light run it earns nothing more.
    with conn:
        conn.execute("UPDATE runs SET status = 'error', effort = 'light', began_ms = 1 "
                     "WHERE trace_id = ?", (retry,))
    assert subagents.escalate_if_stuck(conn, retry) == "stuck: this was already the retry"
    assert len(_family(conn, parent)) == 2 and len(launched) == 1


def test_one_retry_per_stuck_task_is_the_schema_s_rule_too(db):
    """The CAS reads for an earlier retry."""
    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
               "escalated_from) VALUES ('a', 't', 'work', 'auto', '', 1, 'queued', 'stuck')")
    with pytest.raises(sqlite3.IntegrityError):
        db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
                   "escalated_from) VALUES ('b', 't', 'work', 'auto', '', 1, 'queued', "
                   "'stuck')")
    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
               "VALUES ('c', 't', 'work', 'auto', '', 1, 'queued')")
    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
               "VALUES ('d', 't', 'work', 'auto', '', 1, 'queued')")


@pytest.mark.parametrize("case", ["parent-stopped", "parent-cancelled", "deleted", "limit"])
def test_no_retry_for_a_stopped_turn_a_deleted_chat_or_a_turn_at_its_limit(room, chains,
                                                                          launched, case):
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _stuck(conn, parent)
    said = {
        "parent-stopped": "stuck: the turn that started it was stopped",
        "parent-cancelled": "stuck: the turn that started it was stopped",
        "deleted": "stuck: its conversation was deleted",
        "limit": "stuck: this turn has started 4 background tasks, the most one turn may",
    }[case]
    if case == "parent-stopped":
        cancel_mod.request(conn, parent)
    elif case == "parent-cancelled":
        with conn:
            conn.execute("UPDATE runs SET status = 'cancelled' WHERE trace_id = ?", (parent,))
    elif case == "deleted":
        sessions_mod.delete(conn, conversation)
    else:
        for n in range(subagents.spawn_limit() - 1):
            subagents.create_row(conn, parent, f"span-{n}", title=f"t{n}")
    before = len(_family(conn, parent))

    assert subagents.escalate_if_stuck(conn, child) == said
    assert len(_family(conn, parent)) == before and launched == []


def test_a_policy_deny_is_never_retried_on_a_bigger_model(room, chains, launched):
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _stuck(conn, parent, status="error")
    _over(conn, parent)
    SqliteEventSink(conn).emit(Event(trace_id=child, span_id="c1", kind="tool_call",
                                     ts=now_ms(), tool="web_fetch", allowed=0,
                                     status="denied", latency_ms=0))

    assert subagents.escalate_if_stuck(conn, child) == "stuck: denied a tool call, not weak"
    assert len(_family(conn, parent)) == 1 and launched == []


@pytest.mark.parametrize("status,effort", [("ok", "light"), ("budget_exceeded", "standard"),
                                           ("cancelled", "light")])
def test_a_task_that_did_not_stick_on_light_says_nothing_about_being_stuck(
        room, chains, launched, status, effort):
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _stuck(conn, parent, status=status, effort=effort)
    _over(conn, parent)

    assert subagents.escalate_if_stuck(conn, child) is None
    assert len(_family(conn, parent)) == 1 and launched == []


def test_the_report_of_a_stuck_task_says_it_is_being_retried(room, chains, launched):
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _stuck(conn, parent)
    _answered(conn, conversation, parent)

    subagents.deliver_leg(conn, RunOutcome(child, "budget_exceeded", "ignored"))
    subagents.deliver_leg(conn, RunOutcome(child, "budget_exceeded", "ignored"))

    [row] = conn.execute("SELECT content FROM messages WHERE trace_id = ? AND kind = ?",
                         (child, subagents.KIND)).fetchall()
    head, stuck, body = row["content"].split("\n\n", 2)
    assert head == f"Background · {TITLE} · budget_exceeded", "the header the bubble reads"
    assert stuck == f"stuck: ran out of budget on ollama-local/small {RETRYING}"
    assert body == "I found two candidate names so far"
    assert len(launched) == 1, "delivered twice, retried once"


def test_the_report_of_a_task_not_retried_says_why(room, chains, launched):
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _stuck(conn, parent)
    for n in range(subagents.spawn_limit() - 1):
        subagents.create_row(conn, parent, f"span-{n}", title=f"t{n}")
    _answered(conn, conversation, parent)

    subagents.deliver_leg(conn, RunOutcome(child, "budget_exceeded", ""))

    content = conn.execute("SELECT content FROM messages WHERE trace_id = ?",
                           (child,)).fetchone()["content"]
    assert content.split("\n\n")[1] == (
        "stuck: this turn has started 4 background tasks, the most one turn may")
    assert RETRYING not in content and launched == []


@pytest.mark.parametrize("stuck", [True, False], ids=["a-stuck-light-leg", "an-ordinary-leg"])
def test_two_processes_delivering_one_leg_write_one_report(room, chains, launched,
                                                           monkeypatch, stuck):
    """A leg is delivered by more than the door: a CLI `resume` records its outcome where it runs."""
    import contextlib
    import threading

    db_path, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = (_stuck(conn, parent) if stuck
             else _stuck(conn, parent, status="ok", effort="standard"))
    _answered(conn, conversation, parent)

    monkeypatch.setattr(delivery_mod, "_DELIVERING", contextlib.nullcontext())
    both_past_the_read = threading.Barrier(2, timeout=10)
    first_written = threading.Event()
    turns: list[str] = []
    turn_guard = threading.Lock()
    real_line = subagents._stuck_line_beside_the_report
    real_append = sessions_mod.append

    def _line(own, trace_id):
        said = real_line(own, trace_id)
        both_past_the_read.wait()
        with turn_guard:
            second = bool(turns)
            turns.append(threading.current_thread().name)
        if second:
            first_written.wait(10)
        return said

    def _append(*args, **kwargs):
        try:
            return real_append(*args, **kwargs)
        finally:
            first_written.set()

    # `_deliver_now` (core.agent.subagents.delivery) imports this name at its own top level.
    monkeypatch.setattr(delivery_mod, "_stuck_line_beside_the_report", _line)
    monkeypatch.setattr(sessions_mod, "append", _append)
    got: dict[str, object] = {}

    def _deliverer(name: str) -> None:
        with contextlib.closing(subagents._connect(db_path)) as own:
            try:
                got[name] = subagents.deliver_leg(own, RunOutcome(child, "x", "ignored"))
            except Exception as exc:                                      # noqa: BLE001
                got[name] = exc

    workers = [threading.Thread(target=_deliverer, args=(n,), name=n) for n in ("cli", "door")]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(15)
    assert not any(worker.is_alive() for worker in workers)

    assert sorted(map(repr, got.values())) == ["{'delivered': False}", "{'delivered': True}"]
    rows = conn.execute("SELECT content FROM messages WHERE trace_id = ? AND kind = ?",
                        (child, subagents.KIND)).fetchall()
    assert len(rows) == 1, [row["content"] for row in rows]
    assert (RETRYING in rows[0]["content"]) is stuck
    assert len(launched) == (1 if stuck else 0)
    assert len(_family(conn, parent)) == (2 if stuck else 1)


@pytest.mark.parametrize("where,failure", [
    ("rule", ValueError("a plain bug in the rule")),
    ("cas", sqlite3.OperationalError("database is locked")),
], ids=["a-bug-before-the-cas", "a-locked-store-at-the-cas"])
def test_a_retry_that_fails_never_costs_the_stuck_task_its_report(
        room, chains, launched, monkeypatch, caplog, where, failure):
    """The report is the leg's guarantee and the retry is extra."""
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _stuck(conn, parent)
    _answered(conn, conversation, parent)

    def _fails(*_args, **_kwargs):
        raise failure

    if where == "rule":
        monkeypatch.setattr(escalate_mod, "should_escalate", _fails)
    else:
        # `escalate_if_stuck` calls this as a bare name within its own module.
        monkeypatch.setattr(retry_mod, "create_escalation_row", _fails)

    # The catch that logs this now lives in `_stuck_line_beside_the_report`
    # (core.agent.subagents.retry), not core.agent.subagents.tasks.
    with caplog.at_level(logging.ERROR, logger=retry_mod.__name__):
        got = subagents.deliver_leg(conn, RunOutcome(child, "budget_exceeded", "ignored"))

    assert got == {"delivered": True}
    [row] = conn.execute("SELECT content, status FROM messages WHERE trace_id = ? AND kind = ?",
                         (child, subagents.KIND)).fetchall()
    assert row["content"] == (f"Background · {TITLE} · budget_exceeded\n\n"
                              "I found two candidate names so far")
    assert row["status"] == "budget_exceeded"
    assert launched == [] and len(_family(conn, parent)) == 1, "no retry started"
    [said] = [rec for rec in caplog.records if child in rec.getMessage()]
    assert type(failure).__name__ in said.getMessage() and str(failure) in said.getMessage()


def test_on_a_host_the_retry_runs_in_process_and_reports_after_the_stuck_one(
        room, chains, monkeypatch):
    """End to end on the host lane: the light task runs on the light role and sticks; its report lands and says so."""
    from core.agent.loop import run as run_mod

    db_path, conn, _script = room
    roles: list[str] = []

    async def execute(own, request, **_hooks):
        roles.append(request.role)
        sink = SqliteEventSink(own)
        sink.start_run(request.trace_id, request.text, "work", "auto", "fake", Caps(),
                       now_ms(), raw_prompt=request.text, source=request.source)
        ending = "budget_exceeded" if request.role == "background" else "ok"
        status, out = sink.finish_run(request.trace_id, ending, now_ms(),
                                      f"the {request.role} model's answer")
        return RunOutcome(request.trace_id, status, out)

    monkeypatch.setattr(run_mod, "execute_task", execute)
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    body = json.loads(subagents.spawn(conn, {"task": TASK, "title": TITLE, "effort": "light"},
                                      trace_id=parent, span_id="span-spawn"))
    child = body["subagent"]
    _wait(lambda: conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                               (child,)).fetchone()["status"] == "budget_exceeded",
          what="the light task to stick")
    _answered(conn, conversation, parent)

    reports = lambda: conn.execute(  # noqa: E731
        "SELECT trace_id, content FROM messages WHERE kind = ? ORDER BY id",
        (subagents.KIND,)).fetchall()
    _wait(lambda: len(reports()) == 2, what="the stuck report and the retry's")
    retry = subagents.escalated_to(conn, child)
    assert [r["trace_id"] for r in reports()] == [child, retry]
    assert RETRYING in reports()[0]["content"]
    assert reports()[1]["content"].startswith(f"Background · {TITLE} · ok")
    assert roles == ["background", "chat"]

    # A LATE SECOND DELIVERY — a follower's re-ask, a boot catch-up — retries nothing more.
    subagents.deliver_leg(conn, RunOutcome(child, "budget_exceeded", ""))
    assert len(_family(conn, parent)) == 2 and len(reports()) == 2


def test_with_a_room_the_door_asks_the_room_to_run_the_retry_and_follows_it(room, chains,
                                                                           monkeypatch):
    from core.clients import cell as cell_client

    db_path, conn, _script = room
    posted: list[dict] = []
    followed: list[tuple] = []
    monkeypatch.setattr(cell_client, "configured", lambda: True)
    monkeypatch.setattr(cell_client, "post_turn",
                        lambda request, **kw: posted.append({"request": request, **kw})
                        or {"accepted": True})
    monkeypatch.setattr(follower_mod, "follow_in_the_room",
                        lambda path, trace, **kw: followed.append((str(path), trace)) or True)

    def _not_here(*_a, **_k):
        raise AssertionError("the door never runs a retry itself when a room exists")

    monkeypatch.setattr(runbus, "launch", _not_here)
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _stuck(conn, parent)
    _over(conn, parent)

    assert subagents.escalate_if_stuck(conn, child).endswith(RETRYING)

    retry = subagents.escalated_to(conn, child)
    [ask] = posted
    assert ask["kind"] == subagents.KIND and ask["conversation_id"] == conversation
    back = RunRequest.from_dict(ask["request"])
    assert (back.trace_id, back.role, back.source) == (retry, "chat", subagents.KIND)
    assert followed == [(str(db_path), retry)]


def test_the_escalations_begin_turn_carries_the_copied_span_and_depth(room, chains,
                                                                      monkeypatch):
    """The escalated retry's own row copies the stuck task's `parent_trace_id`, `parent_span_id` and `depth`."""
    from core.clients import cell as cell_client
    from core.security import turn as turn_mod

    db_path, conn, _script = room
    seen: list[dict] = []
    monkeypatch.setattr(cell_client, "configured", lambda: True)
    monkeypatch.setattr(cell_client, "post_turn", lambda request, **kw: {"accepted": True})
    monkeypatch.setattr(follower_mod, "follow_in_the_room", lambda path, trace, **kw: True)
    monkeypatch.setattr(turn_mod, "begin_turn",
                        lambda trace, **kw: seen.append({"trace": trace, **kw}) or "a-cap")

    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _stuck(conn, parent)
    _over(conn, parent)

    assert subagents.escalate_if_stuck(conn, child).endswith(RETRYING)

    retry = subagents.escalated_to(conn, child)
    [call] = seen
    assert call["trace"] == retry
    assert call["parent_trace_id"] == parent
    assert call["parent_span_id"] == "span-spawn"
    assert call["depth"] == subagents.MAX_DEPTH


@pytest.mark.parametrize("said", ["the room is not answering",
                                  "the agent is not answering at x (garbled status)"])   # a proxy's BadStatusLine
def test_a_room_that_did_not_take_the_retry_closes_it_and_releases_its_grant(room, chains, monkeypatch, said):
    from core.clients import cell as cell_client
    from core.security import turn as turn_mod

    db_path, conn, _script = room
    followed: list[str] = []
    ended: list[str] = []
    monkeypatch.setattr(turn_mod, "end_turn", ended.append)

    def _down(*_a, **_k):
        raise cell_client.CellUnavailable(said)

    monkeypatch.setattr(cell_client, "configured", lambda: True)
    monkeypatch.setattr(cell_client, "post_turn", _down)
    monkeypatch.setattr(follower_mod, "follow_in_the_room",
                        lambda path, trace, **kw: followed.append(trace) or True)
    parent = _parent(conn, sessions_mod.create(conn, title="c").id)
    child = _stuck(conn, parent)
    _over(conn, parent)

    subagents.escalate_if_stuck(conn, child)

    retry = subagents.escalated_to(conn, child)
    row = conn.execute("SELECT status, output FROM runs WHERE trace_id = ?", (retry,)).fetchone()
    assert row["status"] == "error" and "room did not take" in row["output"]
    assert followed == [retry], "the follower still delivers what the row now says"
    assert ended == [retry], "the grant minted for a retry the room never took is released"


@pytest.mark.parametrize("raised, settled", [
    (RuntimeError("boom"), True),
    ("refused", False),
])
def test_an_unexpected_room_failure_settles_the_retry_but_a_refusal_leaves_it_to_the_follower(
        room, chains, monkeypatch, raised, settled):
    from core.clients import cell as cell_client
    from core.security import turn as turn_mod

    db_path, conn, _script = room
    followed: list[str] = []
    ended: list[str] = []
    monkeypatch.setattr(turn_mod, "end_turn", ended.append)
    boom = cell_client.CellRefused("answered 409", status=409) if raised == "refused" else raised

    def _fail(*_a, **_k):
        raise boom

    monkeypatch.setattr(cell_client, "configured", lambda: True)
    monkeypatch.setattr(cell_client, "post_turn", _fail)
    monkeypatch.setattr(follower_mod, "follow_in_the_room",
                        lambda path, trace, **kw: followed.append(trace) or True)
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _stuck(conn, parent)
    _over(conn, parent)

    subagents.escalate_if_stuck(conn, child)

    retry = subagents.escalated_to(conn, child)
    row = conn.execute("SELECT status, output FROM runs WHERE trace_id = ?",
                       (retry,)).fetchone()
    if settled:
        assert row["status"] == "error" and "RuntimeError" in row["output"]
        assert ended == [retry], "the minted grant is released with the row"
    else:
        assert row["status"] not in ("error", "ok")
        assert ended == []
    assert followed == [retry]


def test_a_room_answer_cut_off_after_its_status_leaves_the_retry_to_the_follower(
        room, chains, monkeypatch):
    """Control for the garbled-response case: `IncompleteRead` is an `HTTPException` too."""
    import http.client

    from core.clients import cell as cell_client

    db_path, conn, _script = room
    followed: list[str] = []

    def _cut(*_a, **_k):
        raise http.client.IncompleteRead(b"par", 10)

    monkeypatch.setattr(cell_client, "configured", lambda: True)
    monkeypatch.setattr(cell_client, "post_turn", _cut)
    monkeypatch.setattr(follower_mod, "follow_in_the_room",
                        lambda path, trace, **kw: followed.append(trace) or True)
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _stuck(conn, parent)
    _over(conn, parent)

    subagents.escalate_if_stuck(conn, child)

    retry = subagents.escalated_to(conn, child)
    row = conn.execute("SELECT status, output FROM runs WHERE trace_id = ?",
                       (retry,)).fetchone()
    assert "did not take" not in (row["output"] or ""), "the agent took it; the row is not closed here"
    assert followed == [retry]


def test_a_resumed_leg_can_read_back_the_role_its_first_leg_ran_on(room, chains):
    """A light task parked on a card has no request when the owner answers."""
    _db, conn, _script = room
    parent = _parent(conn, sessions_mod.create(conn, title="c").id)
    light = subagents.create_row(conn, parent, "s1", title="a", effort="light",
                                 route_why=subagentroute.WHY_BACKGROUND)
    fell_back = subagents.create_row(conn, parent, "s2", title="b", effort="light",
                                     route_why="effort=light → chat chain (no background model set)")

    assert subagentroute.role_of_run(conn, light) == "background"
    assert subagentroute.role_of_run(conn, fell_back) == "chat"
    assert subagentroute.role_of_run(conn, parent) == "chat"
    assert subagentroute.role_of_run(conn, "never-ran") == "chat"


def _approve_a_parked_task(monkeypatch, tmp_path, *, route_why: str) -> tuple:
    """A background task parked on a card, its row saying it ran on the chain `route_why` names."""
    import asyncio
    import threading

    from fastapi.testclient import TestClient

    from core.api import create_app
    from tests.doubles import shown
    from tests.security.test_edit_before_approve import AUTH, TOKEN, _paused_run

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.delenv("OPENASSIST_CELL_URL", raising=False)
    monkeypatch.setattr(slots_mod, "SLOTS", subagents.SubagentSlots(2))
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    client = TestClient(create_app(db_path))
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    _answered(conn, conversation, parent)
    approval_id = _paused_run(conn)
    with conn:
        # THE FIRST LEG RAN ON A CHAIN (`runs.route.chain`), so its resume rebuilds one.
        conn.execute("UPDATE runs SET parent_trace_id = ?, parent_span_id = 'span-spawn', "
                     "depth = 1, conversation_id = ?, route_why = ?, title = ?, route = ? "
                     "WHERE trace_id = 'trace-edit'",
                     (parent, conversation, route_why, TITLE,
                      json.dumps({"chain": [f"{s}/{m}" for s, m in LIGHT]})))
    replay_mod.checkpoint(conn, 'trace-edit', subagents.SPEC_CHECKPOINT, {"effort": "standard", "web": False})
    seen: dict = {}
    ran = threading.Event()

    async def _executed(task, route, ctx, sink, **kwargs):
        seen["route"] = route
        ran.set()
        await asyncio.sleep(0)
        return "ok", "the leg's report", 1

    monkeypatch.setattr("core.agent.loop.run.execute_provider", _executed)
    response = client.post(f"/api/v1/approvals/{approval_id}/decide", headers=AUTH,
                           json={"content_sha256": shown(client, approval_id),
                                 "decision": "approve"})
    assert response.status_code == 200, response.text
    assert ran.wait(10), "the resumed leg never reached the executor"
    _wait(lambda: conn.execute(
        "SELECT 1 FROM messages WHERE trace_id = 'trace-edit' AND kind = 'subagent' "
        "AND status = 'ok'").fetchone(), what="the resumed leg's report")
    conn.close()
    return seen["route"]


@pytest.mark.parametrize("why,chain", [(subagentroute.WHY_BACKGROUND, LIGHT), ("effort=standard → chat chain", CHAT)])
def test_a_task_approved_after_it_parked_continues_on_the_chain_its_row_names(chains, monkeypatch, tmp_path, why, chain):
    """A resumed leg has no request, so its chain is rebuilt from the row."""
    route = _approve_a_parked_task(monkeypatch, tmp_path, route_why=why)
    assert route.chain == tuple(f"{s}/{m}" for s, m in chain), route.chain


def test_a_light_task_whose_light_chain_was_cleared_while_it_parked_continues_on_chat(
        chains, monkeypatch, tmp_path):
    """"Unset" is never an empty chain: an empty `Route.chain` reads as a one-model pick with no fallback."""
    chains.light = ()
    route = _approve_a_parked_task(monkeypatch, tmp_path, route_why=subagentroute.WHY_BACKGROUND)
    assert route.chain == tuple(f"{s}/{m}" for s, m in CHAT), route.chain


@pytest.fixture
def released(monkeypatch):
    """Every release the door asks the gateway for, by its keys."""
    from core.security import gateway_client

    asked: list[list[str]] = []

    def release(keys, timeout_s=5.0):
        asked.append(list(keys))
        return len(asked[-1]), ""

    monkeypatch.setattr(gateway_client, "release_grants", release)
    return asked


def _settle(conn, trace: str, status: str, output: str = "the report") -> None:
    """A queued retry that ran and ended `status`, as its worker leaves the row."""
    sink = SqliteEventSink(conn)
    sink.start_run(trace, "compiled task", "work", "auto", "fake", Caps(), now_ms(),
                   raw_prompt="brief", source="subagent")
    sink.finish_run(trace, status, now_ms(), output)


def test_the_web_allowed_on_a_spawn_lasts_until_the_last_attempt_at_the_task_ends(
        room, chains, launched, released):
    """The retry is a sibling under the same turn and the same spawn span, so it is found by the same `sub:` key."""
    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _stuck(conn, parent)
    _answered(conn, conversation, parent)
    web = f"sub:{parent}:span-spawn"

    subagents.deliver_leg(conn, RunOutcome(child, "budget_exceeded", "ignored"))
    retry = subagents.escalated_to(conn, child)
    assert retry is not None and len(launched) == 1
    assert web not in [key for keys in released for key in keys], 'the web key went while its retry still needed it'
    assert released == [[child]]

    _settle(conn, retry, "ok")
    subagents.deliver_leg(conn, RunOutcome(retry, "ok", "found it"))
    assert released[-1] == [web, retry], "the retry ended and the task's web key stayed"

    # (c) A TURN AT ITS LIMIT: `should_escalate` says the model was weak, the CAS says no.
    busy = _parent(conn, conversation)
    stuck = _stuck(conn, busy, span="span-full")
    for n in range(subagents.spawn_limit() - 1):
        subagents.create_row(conn, busy, f"span-{n}", title=f"t{n}")
    _answered(conn, conversation, busy)
    before = len(released)

    subagents.deliver_leg(conn, RunOutcome(stuck, "budget_exceeded", "ignored"))
    assert subagents.escalated_to(conn, stuck) is None and len(launched) == 1
    named = [key for keys in released[before:] for key in keys]
    assert f"sub:{busy}:span-full" in named, 'a task that will never be retried kept its web key past its last leg'
    report = conn.execute("SELECT content FROM messages WHERE trace_id = ? AND kind = ?",
                          (stuck, subagents.KIND)).fetchone()["content"]
    assert "stuck: this turn has started 4 background tasks" in report


def test_a_host_retry_from_the_stuck_childs_delivery_runs_under_its_own_capability(
        room, chains, monkeypatch):
    """The retry is launched from inside the stuck child's delivery."""
    from core.security import capability as capability_mod
    from core.security import turn as turn_mod

    db_path, conn, script = room
    posted: list[tuple[str, str]] = []

    def gateway(path, body, *, bearer, timeout_s=5.0):
        posted.append((path, bearer))
        if path == "/turns/child":
            return {"version": 5, "error": "a child capability cannot mint a child: "
                                           "depth 1 is the ceiling"}
        if path == "/turns/begin":
            return {"version": 5, "capability": "the-retrys-own-cap"}
        return {"version": 5}

    monkeypatch.setattr(turn_mod, "_post", gateway)
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _stuck(conn, parent)
    _over(conn, parent)

    with capability_mod.use("the-stuck-childs-cap"):
        line = subagents.escalate_if_stuck(conn, child)
    assert line.endswith(RETRYING)
    retry = subagents.escalated_to(conn, child)
    _wait(lambda: conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                               (retry,)).fetchone()[0] not in ("queued", "running"),
          what="the retry to settle")
    row = conn.execute("SELECT status, output FROM runs WHERE trace_id = ?", (retry,)).fetchone()
    assert row["status"] == "ok", row["output"]
    assert len(script.started) == 1
    assert "/turns/child" not in [path for path, _ in posted]
