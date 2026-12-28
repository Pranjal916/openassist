"""The sentinel's per-run posture (`memory`, `internet`) on its answers, kept on the run."""

from __future__ import annotations

from pathlib import Path

import pytest

from core.agent import gate as loopgate
from core.db.events import SqliteEventSink
from core.views.reads.trace import steps_of
from core.security import gateway_client as g
from core.security import posture
from core.security.gateway_client import Decision
from core.types import Caps, Context, Task
from tests.doubles import fresh_db


@pytest.fixture
def db(tmp_path):
    conn = fresh_db(tmp_path / "p.db")
    yield conn
    conn.close()


def _run(conn, trace: str, parent: str | None = None) -> None:
    SqliteEventSink(conn).start_run(trace, "hi", "work", "cheap", "provider:custom", Caps(), 1,
                                    raw_prompt="hi", model="m")
    if parent:
        conn.execute("UPDATE runs SET parent_trace_id = ? WHERE trace_id = ?", (parent, trace))
        conn.commit()


def _flags(conn, trace: str) -> tuple[int, int]:
    row = conn.execute("SELECT posture_memory, posture_internet FROM runs WHERE trace_id = ?",
                       (trace,)).fetchone()
    return row[0], row[1]


def _answer(memory: bool = False, internet: bool = False) -> Decision:
    return Decision("allow", "allowed", "", posture_memory=memory, posture_internet=internet)


def test_the_client_decodes_the_posture_and_an_answer_without_one_decodes_to_neither():
    wire = {"decision": "allow", "rule": "allowed", "reason": ""}
    got = g._decision_from_payload({**wire, "posture": {"memory": True, "internet": False}})
    assert (got.posture_memory, got.posture_internet) == (True, False)
    for none in (wire, {**wire, "posture": None}, {**wire, "posture": "both"},
                 {**wire, "posture": {"memory": "yes", "internet": 1}}):
        got = g._decision_from_payload(none)
        assert (got.posture_memory, got.posture_internet) == (False, False), none


def test_a_flag_once_raised_stays_raised(db):
    _run(db, "t")
    posture.record(db, "t", _answer(memory=True))
    assert _flags(db, "t") == (1, 0)
    posture.record(db, "t", _answer())                 # a later answer that says nothing
    posture.record(db, "t", _answer(internet=True))
    posture.record(db, "t", _answer())
    assert _flags(db, "t") == (1, 1)


def test_a_childs_read_raises_its_parents_flags_too(db):
    _run(db, "par")
    _run(db, "kid", "par")
    posture.record(db, "kid", _answer(internet=True))
    assert _flags(db, "kid") == (0, 1) and _flags(db, "par") == (0, 1)
    posture.record(db, "par", _answer(memory=True))
    assert _flags(db, "kid") == (0, 1), "a parent's later read does not reach down into a child"


def test_a_run_nobody_recorded_and_a_missing_connection_change_nothing(db):
    posture.record(db, "nobody", _answer(memory=True))     # no such run: no row, no error
    posture.record(None, "t", _answer(memory=True))
    posture.record(db, "", _answer(memory=True))
    assert db.execute("SELECT COUNT(*) FROM runs").fetchone()[0] == 0


def test_the_stored_trace_says_both_read_only_when_both_were(db):
    for trace, (memory, internet) in {"none": (False, False), "mem": (True, False),
                                      "web": (False, True), "both": (True, True)}.items():
        _run(db, trace)
        posture.record(db, trace, _answer(memory, internet))
    got = {t: steps_of(db, t)["posture"] for t in ("none", "mem", "web", "both")}
    assert got == {"none": {"memory_and_web": None}, "mem": {"memory_and_web": None},
                   "web": {"memory_and_web": None}, "both": {"memory_and_web": "both read"}}


def test_the_gate_keeps_the_posture_of_whichever_answer_decided_the_call(db):
    _run(db, "t")
    ask = {"n": 0}

    def authorize(**kw):
        ask["n"] += 1
        return _answer(memory=True)

    class Call:
        name, arguments, id = "memory_read", {"path": "notes/x.md"}, "c1"

    verdict = loopgate.decide(
        Call(), conn=db, task=Task(prompt="x", ns="work"), ctx=Context(trace_id="t"),
        workdir=Path("."), decided={}, done={}, wall_s=30.0, authorize=authorize)
    assert verdict.allowed and ask["n"] == 1
    assert _flags(db, "t") == (1, 0)

    # a verdict the group gate took earlier is recorded through the same door
    _run(db, "u")
    grouped = {"c1": _answer(internet=True)}
    loopgate.decide(Call(), conn=db, task=Task(prompt="x", ns="work"), ctx=Context(trace_id="u"),
                    workdir=Path("."), decided=grouped, done={}, wall_s=30.0, authorize=authorize)
    assert ask["n"] == 1 and _flags(db, "u") == (0, 1)


def test_a_resumed_call_keeps_the_posture_of_the_answer_that_let_it_run(db):
    _run(db, "t")
    loopgate.guard_refuses_the_resume(
        {"tool": "memory_read", "span_id": "c1", "arguments": {"path": "notes/x.md"}},
        None, ns="work", workdir=Path("."), trace_id="t",
        authorize=lambda **kw: _answer(memory=True, internet=True), conn=db)
    assert _flags(db, "t") == (1, 1)


def test_a_performed_resume_keeps_the_posture_of_the_answer_that_let_it_run(db, monkeypatch):
    """`perform_through_the_guard`, the path a resumed fetch or search comes back through."""
    from core.agent import toolbox as tools_mod
    from core.security.gateway_client import Run

    _run(db, "t")
    monkeypatch.setattr(
        tools_mod, "run_through_the_gateway",
        lambda *a, **kw: (Run(decision=_answer(internet=True), ran=True, body="page"), "page"))
    loopgate.perform_through_the_guard(
        {"tool": "web_fetch", "span_id": "c1", "arguments": {"url": "https://example.com"}},
        None, ns="work", workdir=Path("."), trace_id="t", conn=db)
    assert _flags(db, "t") == (0, 1)


def test_a_turn_handed_the_memory_block_has_read_memory_and_a_fetch_makes_it_both(db):
    """The sentinel never sees the per-turn block; core raises `memory` when it stamps the run."""
    from types import SimpleNamespace
    from core.agent.loop import run as loop_run

    _run(db, "chat")
    _run(db, "bare")
    request = SimpleNamespace(job=None)
    loop_run._stamp_provenance(db, Context(trace_id="chat"), request,
                               [{"path": "MEMORY.md", "line_no": 0, "reason": "head"}], None)
    loop_run._stamp_provenance(db, Context(trace_id="bare"), request, [], None)
    assert _flags(db, "chat") == (1, 0) and _flags(db, "bare") == (0, 0)
    posture.record(db, "chat", _answer(internet=True))
    posture.record(db, "bare", _answer(internet=True))
    assert steps_of(db, "chat")["posture"] == {"memory_and_web": "both read"}
    assert steps_of(db, "bare")["posture"] == {"memory_and_web": None}
