"""`DispatchMixin._bash_reauthorize`: the one callback `core.agent.bash` is handed to ask for a fresh exec ticket after the runner refuses one `wrong_boot`."""

from __future__ import annotations

from pathlib import Path

from core.agent import gate as loopgate
from core.agent.turn import AgentLoop
from core.db.events import SqliteEventSink
from core.security.gateway_client import Decision
from core.types import Caps, Context, Task, now_ms

import pytest
from tests.doubles import fresh_db

pytestmark = pytest.mark.usefixtures("host_lane")


class _FakeClient:
    provider = "ollama-local"


class _Call:
    def __init__(self, name: str, arguments: dict, id: str = "c1") -> None:
        self.name, self.arguments, self.id = name, arguments, id


def _loop(conn) -> AgentLoop:
    return AgentLoop(conn, client=_FakeClient(), model="m")


def _running_run(conn, trace_id: str = "t-reauth") -> str:
    SqliteEventSink(conn).start_run(trace_id, "a task", "work", "cheap",
                                    "provider:ollama-local", Caps(), now_ms())
    return trace_id


def _reauthorize(loop, *, trace_id: str, authorize):
    task = Task(prompt="x", ns="work")
    ctx = Context(trace_id=trace_id)
    call = _Call("bash", {"command": "echo hi"})
    return loop._bash_reauthorize(
        call, task=task, ctx=ctx, workdir=Path("/workspace"), decided={}, done={},
        caps=Caps(), wall_used=lambda: 0.0, authorize=authorize)


def test_the_retry_asks_decide_again_and_returns_its_fresh_ticket(tmp_path, monkeypatch):
    conn = fresh_db(tmp_path / "m.db")
    trace_id = _running_run(conn)
    loop = _loop(conn)

    def fake_authorize(**_kwargs):
        return Decision("allow", "allowed", "ok", exec_ticket="tkt-retry")

    reauthorize = _reauthorize(loop, trace_id=trace_id, authorize=fake_authorize)
    assert reauthorize() == "tkt-retry"


def test_a_retry_under_an_unapproved_plan_mints_no_ticket_and_files_no_second_card(tmp_path):
    from core.agent.loop import mode as mode_mod

    conn = fresh_db(tmp_path / "m.db")
    trace_id = _running_run(conn)
    mode_mod.stamp(conn, trace_id, type("R", (), {"mode": mode_mod.PLAN, "plan_approved": False})())
    loop = _loop(conn)

    def fake_authorize(**_kwargs):
        return Decision("allow", "allowed", "ok", exec_ticket="tkt-should-never-be-minted")

    reauthorize = _reauthorize(loop, trace_id=trace_id, authorize=fake_authorize)
    assert reauthorize() == "", "a held retry must report no ticket, never guess one"
    assert conn.execute("SELECT COUNT(*) FROM approvals WHERE trace_id = ?", (trace_id,)).fetchone()[0] == 0, (
        "the retry filed a card of its own")


def test_an_exception_from_the_retrys_own_decide_falls_back_to_no_ticket(
        tmp_path, monkeypatch):
    conn = fresh_db(tmp_path / "m.db")
    trace_id = _running_run(conn)
    loop = _loop(conn)

    def blows_up(call, **_kwargs):  # `call` is positional in the real call site
        raise RuntimeError("a database hiccup, not a policy decision")

    monkeypatch.setattr(loopgate, "decide", blows_up)

    reauthorize = _reauthorize(loop, trace_id=trace_id, authorize=lambda **_k: None)
    assert reauthorize() == "", "the retry's own exception must not propagate past this callback"
