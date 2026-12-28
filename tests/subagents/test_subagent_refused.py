"""A background task the gateway would not give access to still reports back."""

from __future__ import annotations

import contextlib
import time

import pytest


from core.config import routing as dial_mod
from core.agent.loop import runbus
from core.agent.subagents import retry as retry_mod
from core.security import capability as capability_mod
from core.security import turn as turn_mod
from core.sessions import store as sessions_mod
from core.agent.subagents import tasks as subagents
from tests.doubles import answered_parent, parent_run
from tests.subagents.test_subagent_escalation import chains  # noqa: F401
from tests.subagents.test_subagents import _wait, room  # noqa: F401

REASON = "depth-exceeded: no deeper than the policy allows"


def test_a_refused_child_reports_back_to_its_parent(room, monkeypatch):
    _db, conn, _script = room
    monkeypatch.setattr(dial_mod.Dial, "model_chain",
                        lambda self, role: (("ollama-local", "qwen2.5:7b-instruct"),))
    monkeypatch.setattr(turn_mod, "child_turn_answer", lambda *a, **k: ("", REASON))
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)

    with capability_mod.use("the-parents-capability"):
        subagents.spawn(conn, {"task": "find X", "title": "look it up"},
                        trace_id=parent, span_id="span-spawn")

    child = conn.execute("SELECT trace_id FROM runs WHERE parent_trace_id = ?",
                         (parent,)).fetchone()["trace_id"]
    _wait(lambda: conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                               (child,)).fetchone()["status"] == "error", what="the refusal")
    answered_parent(conn, conversation, parent)
    _wait(lambda: conn.execute("SELECT 1 FROM messages WHERE trace_id = ? AND kind = ?",
                               (child, subagents.KIND)).fetchone(), what="the report")
    time.sleep(0.2)
    rows = conn.execute("SELECT content, status FROM messages WHERE trace_id = ? AND kind = ?",
                        (child, subagents.KIND)).fetchall()
    assert len(rows) == 1, rows
    assert rows[0]["status"] == "error"
    assert rows[0]["content"].startswith("Background · look it up · error")
    assert REASON in rows[0]["content"]


def test_a_refused_light_child_is_not_retried_through_a_trusted_mint(room, chains, monkeypatch):  # noqa: F811
    """`error` reads as stuck, but a refusal ran nothing: no bigger model is the cure."""
    _db, conn, _script = room
    launched = []
    monkeypatch.setattr(retry_mod, "_launch_escalation", lambda *a, **k: launched.append(a))
    monkeypatch.setattr(turn_mod, "child_turn_answer", lambda *a, **k: ("", REASON))
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)

    with capability_mod.use("the-parents-capability"):
        subagents.spawn(conn, {"task": "find X", "title": "look it up", "effort": "light"},
                        trace_id=parent, span_id="span-spawn")

    child = conn.execute("SELECT trace_id, effort FROM runs WHERE parent_trace_id = ?",
                         (parent,)).fetchone()
    assert child["effort"] == "light"
    _wait(lambda: conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                               (child["trace_id"],)).fetchone()["status"] == "error",
          what="the refusal")
    answered_parent(conn, conversation, parent)
    _wait(lambda: conn.execute("SELECT 1 FROM messages WHERE trace_id = ? AND kind = ?",
                               (child["trace_id"], subagents.KIND)).fetchone(), what="the report")
    time.sleep(0.2)
    content = conn.execute("SELECT content FROM messages WHERE trace_id = ? AND kind = ?",
                           (child["trace_id"], subagents.KIND)).fetchone()["content"]
    assert REASON in content and "retrying" not in content
    assert subagents.escalated_to(conn, child["trace_id"]) is None
    assert launched == []


def test_a_refused_root_turn_writes_no_report_row(room, monkeypatch):
    """The control for the gate: only a background task reports through `finish`."""
    from core.agent.loop import run as run_mod
    from core.agent.loop.outcome import RunRequest

    db_path, _conn, _script = room
    finished = []

    async def refuses(*_a, **_k):
        raise turn_mod.MintRefused("t-root was not minted a capability")

    monkeypatch.setattr(run_mod, "execute_task", refuses)
    with pytest.raises(turn_mod.MintRefused):
        runbus.launch(db_path, RunRequest(text="hi", trace_id="t-root"),
                      finish=lambda *a: finished.append(a)).result(timeout=20)
    assert finished == []
    with contextlib.suppress(Exception):
        runbus.backlog_of("t-root")


def test_a_task_that_never_started_for_another_reason_says_so_and_is_not_retried(
        room, chains, monkeypatch, caplog):  # noqa: F811
    """The check keys on the task never having begun."""
    from core.agent.loop import replay as replay_mod

    _db, conn, _script = room
    launched = []
    monkeypatch.setattr(retry_mod, "_launch_escalation", lambda *a, **k: launched.append(a))

    def locked(*_a, **_k):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(replay_mod, "checkpoint", locked)
    conversation = sessions_mod.create(conn, title="c").id
    parent = parent_run(conn, conversation)
    subagents.spawn(conn, {"task": "find X", "title": "look it up", "effort": "light"},
                    trace_id=parent, span_id="span-spawn")
    child = conn.execute("SELECT trace_id FROM runs WHERE parent_trace_id = ?",
                         (parent,)).fetchone()["trace_id"]
    answered_parent(conn, conversation, parent)
    _wait(lambda: conn.execute("SELECT 1 FROM messages WHERE trace_id = ? AND kind = ?",
                               (child, subagents.KIND)).fetchone(), what="the report")
    content = conn.execute("SELECT content FROM messages WHERE trace_id = ? AND kind = ?",
                           (child, subagents.KIND)).fetchone()["content"]
    assert "stuck: it never started, so a bigger model is not the cure" in content
    assert "refused" not in content.split("stuck:")[1]
    assert launched == []


def test_a_report_that_fails_to_deliver_is_logged_not_raised(caplog):
    import logging

    from core.agent.subagents.delivery import report_a_refusal

    def breaks(*_a):
        raise RuntimeError("the thread is locked")

    with caplog.at_level(logging.ERROR, logger="core.agent.subagents.delivery"):
        report_a_refusal(None, "t-1", "refused", breaks)
    assert any(r.exc_info and "t-1" in r.getMessage() for r in caplog.records), caplog.text
