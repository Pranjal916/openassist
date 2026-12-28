"""A background task limited to a scope when it is spawned, and a leg that keeps it."""

from __future__ import annotations

import json

import pytest

from core.agent.loop import replay as replay_mod
from core.security import capability as capability_mod
from core.security import turn as turn_mod
from core.sessions import store as sessions_mod
from core.agent.subagents import follower as follower_mod
from core.agent.subagents import spawn as spawn_mod
from core.agent.subagents import tasks as subagents
from tests.doubles import parent_run
from tests.subagents.test_subagent_escalation import (  # noqa: F401
    RETRYING, TASK, TITLE, _answered, _over, _parent, _stuck, chains)
from tests.subagents.test_subagents import _wait, room  # noqa: F401


@pytest.fixture
def gateway(monkeypatch):
    """The sentinel's `/turns/*`, recording every body that is posted to it."""
    posted: list[tuple[str, dict]] = []

    def post(path, body, *, bearer, timeout_s=5.0):
        posted.append((path, dict(body)))
        return {"version": 5, "capability": "kid-cap"}

    monkeypatch.setattr(turn_mod, "_post", post)
    return posted


def _minted(posted, path):
    return [body for p, body in posted if p == path]


def _spawn(conn, **extra):
    parent = parent_run(conn, sessions_mod.create(conn, title="c").id)
    with capability_mod.use("parent-cap"):
        return json.loads(subagents.spawn(
            conn, {"task": TASK, "title": TITLE, **extra}, trace_id=parent,
            span_id="span-x"))


def _keep(conn, trace, payload) -> None:
    replay_mod.checkpoint(conn, trace, subagents.SPEC_CHECKPOINT, payload)


def _keep_raw(conn, trace, raw, seq=99) -> None:
    with conn:
        conn.execute("INSERT INTO checkpoints (trace_id, seq, kind, payload, ts) "
                     "VALUES (?, ?, ?, ?, 0)", (trace, seq, subagents.SPEC_CHECKPOINT, raw))


def _scoped_stuck(conn, parent, scope="memory-read") -> str:
    child = _stuck(conn, parent)
    _keep(conn, child, {"effort": "light", "web": True, "scope": scope})
    return child


def test_a_scoped_spawn_mints_its_child_with_that_scope(room, chains, gateway):
    _db, conn, _script = room
    body = _spawn(conn, scope="memory-read")
    assert body.get("status") == "queued", body
    [ask] = _minted(gateway, "/turns/child")
    assert ask["scope"] == "memory-read"
    assert ask["trace_id"] == body["subagent"]


def test_a_scoped_task_is_offered_only_its_scope_and_no_plugin(room, chains, gateway):
    """A task spawned on `memory-read` was offered `web_search`, and the gateway then refused it `scope-outside`."""
    _db, conn, _script = room
    scoped = _spawn(conn, scope="memory-read")["subagent"]
    plain = _spawn(conn)["subagent"]
    assert subagents.offered(conn, scoped) == {"memory_search", "memory_read"} & subagents.offered(conn, plain)
    assert "web_search" in subagents.offered(conn, plain), "the control: an unscoped task keeps the web"
    assert spawn_mod.plugins_withheld(conn, scoped) and not spawn_mod.plugins_withheld(conn, plain)


def test_a_spawn_without_scope_sends_no_scope(room, chains, gateway):
    _db, conn, _script = room
    body = _spawn(conn)
    assert body.get("status") == "queued", body
    [ask] = _minted(gateway, "/turns/child")
    assert "scope" not in ask


def test_an_unknown_scope_is_refused_before_launch(room, chains, gateway):
    _db, conn, _script = room
    before = conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0]
    body = _spawn(conn, scope="everything")
    assert body["error"] == "spawn-invalid" and body["is_error"] is True
    assert "memory-read" in body["message"] and "curate" in body["message"]
    assert "everything" in body["message"]
    assert gateway == [], "nothing was minted"
    assert conn.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == before + 1, "only the parent's own row exists"


def test_a_retry_on_the_host_keeps_its_scope(room, chains, gateway):
    _db, conn, _script = room
    parent = _parent(conn, sessions_mod.create(conn, title="c").id)
    child = _scoped_stuck(conn, parent)
    _over(conn, parent)

    with capability_mod.use("the-stuck-childs-cap"):
        assert subagents.escalate_if_stuck(conn, child).endswith(RETRYING)

    retry = subagents.escalated_to(conn, child)
    [begin] = [b for b in _minted(gateway, "/turns/begin") if b["trace_id"] == retry]
    assert begin["scope"] == "memory-read"
    assert replay_mod.last_checkpoint(conn, retry, subagents.SPEC_CHECKPOINT)["scope"] == (
        "memory-read"), "the retry's own checkpoint keeps it for the retry's own resume"


def test_a_retry_through_the_room_keeps_its_scope_and_states_its_conversation(room, chains, monkeypatch):
    from core.clients import cell as cell_client

    _db, conn, _script = room
    seen: list[dict] = []
    monkeypatch.setattr(cell_client, "configured", lambda: True)
    monkeypatch.setattr(cell_client, "post_turn", lambda request, **kw: {"accepted": True})
    monkeypatch.setattr(follower_mod, "follow_in_the_room", lambda path, trace, **kw: True)
    monkeypatch.setattr(turn_mod, "begin_turn",
                        lambda trace, **kw: seen.append({"trace": trace, **kw}) or "a-cap")
    session = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, session)
    child = _scoped_stuck(conn, parent)
    _over(conn, parent)

    assert subagents.escalate_if_stuck(conn, child).endswith(RETRYING)
    [call] = seen
    assert call["scope"] == "memory-read" and call["session_id"] == session


def test_a_retry_on_the_host_states_the_conversation_it_belongs_to(room, chains, gateway):
    _db, conn, _script = room
    session = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, session)
    child = _scoped_stuck(conn, parent)
    _over(conn, parent)

    with capability_mod.use("the-stuck-childs-cap"):
        assert subagents.escalate_if_stuck(conn, child).endswith(RETRYING)

    retry = subagents.escalated_to(conn, child)
    [begin] = [b for b in _minted(gateway, "/turns/begin") if b["trace_id"] == retry]
    assert begin["session_id"] == session, "the sentinel reads the retry for its conversation"


def test_an_unscoped_retry_sends_no_scope(room, chains, gateway):
    _db, conn, _script = room
    parent = _parent(conn, sessions_mod.create(conn, title="c").id)
    child = _stuck(conn, parent)
    _over(conn, parent)

    with capability_mod.use("the-stuck-childs-cap"):
        assert subagents.escalate_if_stuck(conn, child).endswith(RETRYING)

    begins = _minted(gateway, "/turns/begin")
    assert begins and all("scope" not in b for b in begins)


def _park(conn, monkeypatch, payload=None, raw=None) -> str:
    """A parked background task, resumable out of process, with `begin_turn` recorded."""
    from core.clients import cell as cell_client

    child = subagents.create_row(conn, parent_run(conn, sessions_mod.create(conn, title="c").id),
                                 "span-1", title="t")
    with conn:
        conn.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = ?", (child,))
    if payload is not None:
        _keep(conn, child, payload)
    if raw is not None:
        _keep_raw(conn, child, raw)
    monkeypatch.setattr(replay_mod, "plan_resume",
                        lambda *a, **k: type("Plan", (), {"resumable": True})())
    monkeypatch.setattr(cell_client, "configured", lambda: True)
    monkeypatch.setattr(cell_client, "post_resume", lambda trace, **kw: {})
    monkeypatch.setattr(follower_mod, "follow_in_the_room", lambda *a, **k: True)
    return child


@pytest.mark.parametrize("scope", ["memory-read", None])
def test_a_resumed_leg_keeps_its_scope_and_states_its_conversation(room, monkeypatch, scope):
    db_path, conn, _script = room
    seen: list[dict] = []
    monkeypatch.setattr(turn_mod, "begin_turn",
                        lambda trace, **kw: seen.append({"trace": trace, **kw}) or "a-cap")
    child = _park(conn, monkeypatch, {"effort": "standard", "web": False, **({"scope": scope} if scope else {})})

    assert subagents.resume_in_the_background(conn, child, db_path=db_path) is True
    [call] = seen
    assert call.get("scope") == scope or (not scope and not call.get("scope"))
    assert call["session_id"] == conn.execute(
        "SELECT conversation_id FROM runs WHERE trace_id = ?", (child,)).fetchone()[0]


def test_a_room_that_refuses_the_resume_releases_the_grant_it_just_minted(room, monkeypatch):
    from core.clients import cell as cell_client
    from core.agent.subagents import legs

    db_path, conn, _script = room
    ended: list[str] = []
    monkeypatch.setattr(turn_mod, "begin_turn", lambda trace, **kw: "a-cap")
    monkeypatch.setattr(turn_mod, "end_turn", lambda trace: ended.append(trace))
    child = _park(conn, monkeypatch, {"effort": "standard", "web": False})

    def _down(*_a, **_k):
        raise cell_client.CellUnavailable("not answering")

    monkeypatch.setattr(cell_client, "post_resume", _down)

    with pytest.raises(cell_client.CellUnavailable):
        subagents.resume_in_the_background(conn, child, db_path=db_path)

    assert ended == [child]
    assert child not in legs._RESUMING


def test_a_task_with_no_spec_checkpoint_is_not_resumed_unscoped(room, monkeypatch):
    """Every spawn checkpoints before it launches, so none means the write failed."""
    db_path, conn, _script = room
    seen: list[dict] = []
    monkeypatch.setattr(turn_mod, "begin_turn",
                        lambda trace, **kw: seen.append({"trace": trace, **kw}) or "a-cap")
    child = _park(conn, monkeypatch)

    with pytest.raises(turn_mod.MintRefused):
        subagents.resume_in_the_background(conn, child, db_path=db_path)

    assert seen == []


def test_a_scoped_spawn_whose_checkpoint_write_failed_is_not_retried_unscoped(
        room, chains, gateway, monkeypatch):
    _db, conn, _script = room
    real = replay_mod.checkpoint

    def failing(c, trace, kind, payload):
        if kind == subagents.SPEC_CHECKPOINT:
            raise RuntimeError("database is locked")
        return real(c, trace, kind, payload)

    monkeypatch.setattr(replay_mod, "checkpoint", failing)
    parent = parent_run(conn, sessions_mod.create(conn, title="c").id)
    with capability_mod.use("parent-cap"):
        body = json.loads(subagents.spawn(
            conn, {"task": TASK, "title": TITLE, "effort": "light", "scope": "memory-read"},
            trace_id=parent, span_id="span-x"))
    assert body["error"] == "spawn-failed"
    child = conn.execute("SELECT trace_id FROM runs WHERE parent_trace_id = ?",
                         (parent,)).fetchone()["trace_id"]
    monkeypatch.setattr(replay_mod, "checkpoint", real)
    _over(conn, parent)
    with conn:   # AS IF IT HAD RUN: a task that never began is not retried at all
        conn.execute("UPDATE runs SET began_ms = 1 WHERE trace_id = ?", (child,))
    before = len(gateway)

    line = subagents.escalate_if_stuck(conn, child)

    assert line is not None and line.startswith("stuck: ") and RETRYING not in line
    assert subagents.escalated_to(conn, child) is None
    assert [p for p, _ in gateway[before:] if p == "/turns/begin"] == []


@pytest.mark.parametrize("raw", ["{not json", "[]", '{"scope": 7}'])
def test_a_resume_whose_scope_cannot_be_read_does_not_run_unscoped(room, monkeypatch, raw):
    """FAIL CLOSED: a checkpoint that exists but cannot be read might have carried a scope."""
    db_path, conn, _script = room
    seen: list[dict] = []
    monkeypatch.setattr(turn_mod, "begin_turn",
                        lambda trace, **kw: seen.append({"trace": trace, **kw}) or "a-cap")
    child = _park(conn, monkeypatch, raw=raw)

    with pytest.raises(turn_mod.MintRefused):
        subagents.resume_in_the_background(conn, child, db_path=db_path)

    assert seen == []
    assert conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                        (child,)).fetchone()["status"] == "needs_approval"


def test_a_retry_whose_scope_cannot_be_read_starts_nothing(room, chains, gateway):
    _db, conn, _script = room
    parent = _parent(conn, sessions_mod.create(conn, title="c").id)
    child = _stuck(conn, parent)
    _keep_raw(conn, child, "{not json")
    _over(conn, parent)

    line = subagents.escalate_if_stuck(conn, child)

    assert line is not None and "could not be read" in line and RETRYING not in line
    assert subagents.escalated_to(conn, child) is None and gateway == []


def test_a_refused_retry_says_why_in_the_report(room, chains, gateway, caplog):
    """A retry refused before it starts (no spec checkpoint, so its scope is unknown) is an expected."""
    import logging

    from core.agent.loop.outcome import RunOutcome
    from core.agent.subagents import retry as retry_mod

    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _stuck(conn, parent)
    with conn:
        conn.execute("DELETE FROM checkpoints WHERE trace_id = ? AND kind = ?",
                     (child, subagents.SPEC_CHECKPOINT))
    _answered(conn, conversation, parent)

    with caplog.at_level(logging.DEBUG, logger=retry_mod.__name__):
        got = subagents.deliver_leg(conn, RunOutcome(child, "budget_exceeded", "ignored"))

    assert got == {"delivered": True}
    [row] = conn.execute("SELECT content FROM messages WHERE trace_id = ? AND kind = ?",
                         (child, subagents.KIND)).fetchall()
    assert "stuck: " in row["content"] and "no spec checkpoint" in row["content"]
    assert RETRYING not in row["content"]
    assert [r for r in caplog.records if r.levelno >= logging.ERROR] == []
    [warned] = [r for r in caplog.records
                if r.levelno == logging.WARNING and r.name == retry_mod.__name__]
    assert child in warned.getMessage() and warned.exc_info is None
    assert subagents.escalated_to(conn, child) is None and gateway == []


def test_an_unexpected_failure_in_the_retry_still_logs_an_error(
        room, chains, gateway, caplog, monkeypatch):
    """NEGATIVE CONTROL: only the refusal is softened; a plain bug keeps its ERROR."""
    import logging

    from core.agent.loop.outcome import RunOutcome
    from core.agent.subagents import retry as retry_mod

    _db, conn, _script = room
    conversation = sessions_mod.create(conn, title="c").id
    parent = _parent(conn, conversation)
    child = _scoped_stuck(conn, parent)
    _answered(conn, conversation, parent)

    def boom(*_a, **_k):
        raise ValueError("a plain bug")

    monkeypatch.setattr(retry_mod, "kept_scope", boom)
    with caplog.at_level(logging.DEBUG, logger=retry_mod.__name__):
        subagents.deliver_leg(conn, RunOutcome(child, "budget_exceeded", "ignored"))

    [err] = [r for r in caplog.records if r.levelno >= logging.ERROR]
    assert "a plain bug" in err.getMessage() and err.exc_info is not None


def _parked_in_the_relay(conn, payload, subagent=True) -> str:
    if subagent:
        child = subagents.create_row(
            conn, parent_run(conn, sessions_mod.create(conn, title="c").id), "span-1", title="t")
        if payload is not None:
            _keep(conn, child, payload)
        return child
    return parent_run(conn, sessions_mod.create(conn, title="c").id, status="needs_approval")


def test_a_cli_resume_of_a_scoped_task_on_the_host_mints_with_its_scope(room, monkeypatch):
    import asyncio

    from core.clients import cell as cell_client
    from core.agent.loop import relay, resume as resume_mod

    _db, conn, _script = room
    seen: list[dict] = []
    monkeypatch.setattr(cell_client, "configured", lambda: False)
    monkeypatch.setattr(turn_mod, "begin_turn", lambda trace, **kw: seen.append(kw) or "cap")
    monkeypatch.setattr(turn_mod, "end_turn", lambda trace: None)

    async def resumed(*a, **k):
        return None

    monkeypatch.setattr(resume_mod, "resume_run", resumed)
    child = _parked_in_the_relay(conn, {"effort": "standard", "web": False, "scope": "memory-read"})
    asyncio.run(relay.resume_anywhere(conn, child))
    assert seen[0]["scope"] == "memory-read"

    seen.clear()
    chat = _parked_in_the_relay(conn, None, subagent=False)
    asyncio.run(relay.resume_anywhere(conn, chat))
    assert not seen[0].get("scope"), "a chat turn's resume names no scope"


def test_a_cli_resume_of_a_scoped_task_through_the_room_mints_with_its_scope(room, monkeypatch):
    from core.clients import cell as cell_client
    from core.agent.loop import relay

    db_path, conn, _script = room
    seen: list[dict] = []
    monkeypatch.setattr(cell_client, "configured", lambda: True)
    monkeypatch.setattr(cell_client, "post_resume", lambda trace, **kw: {})
    monkeypatch.setattr(turn_mod, "begin_turn", lambda trace, **kw: seen.append(kw) or "cap")
    child = _parked_in_the_relay(conn, {"effort": "standard", "web": False, "scope": "memory-read"})
    relay.resume_in_the_room(db_path, child)
    _wait(lambda: seen, what="the resume to mint")
    assert seen[0]["scope"] == "memory-read"

    seen.clear()
    chat = _parked_in_the_relay(conn, None, subagent=False)
    relay.resume_in_the_room(db_path, chat)
    _wait(lambda: seen, what="the chat resume to mint")
    assert not seen[0].get("scope")


def test_a_cli_resume_of_a_task_with_no_checkpoint_mints_nothing(room, monkeypatch):
    from core.clients import cell as cell_client
    from core.agent.loop import relay

    db_path, conn, _script = room
    seen: list[dict] = []
    monkeypatch.setattr(cell_client, "configured", lambda: True)
    monkeypatch.setattr(cell_client, "post_resume", lambda trace, **kw: {})
    monkeypatch.setattr(turn_mod, "begin_turn", lambda trace, **kw: seen.append(kw) or "cap")
    child = _parked_in_the_relay(conn, None)
    with pytest.raises(turn_mod.MintRefused):
        relay.resume_in_the_room(db_path, child).result(timeout=10)
    assert seen == []


def test_strict_mode_holds_for_a_subagent_run_whose_parent_column_is_empty(room, monkeypatch):
    """The relay's strict scope read does not hang on `parent_trace_id` alone."""
    from core.agent.loop import relay

    _db, conn, _script = room
    child = _parked_in_the_relay(conn, None)
    with conn:
        conn.execute("UPDATE runs SET parent_trace_id = NULL, source = 'subagent' "
                     "WHERE trace_id = ?", (child,))
    with pytest.raises(turn_mod.MintRefused):
        relay._scope_of_a_resumed(conn, child)

    chat = _parked_in_the_relay(conn, None, subagent=False)
    assert relay._scope_of_a_resumed(conn, chat) == ""
