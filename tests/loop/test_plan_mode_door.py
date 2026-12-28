"""Plan mode at admission: the turn stops on the held-plan stop before anything runs."""
from __future__ import annotations

import asyncio

import pytest

from core.agent.loop import run as run_mod
from core.agent.loop.outcome import RunRequest
from tests.doubles import use_scripted_model


@pytest.fixture
def executed(db, monkeypatch):
    """The executor, recording whether a plan let the turn reach it."""
    use_scripted_model(monkeypatch, lambda: None)
    ran: list[int] = []

    async def executes(*args, **kwargs):
        ran.append(1)
        return "ok", "done", 1

    monkeypatch.setattr(run_mod, "execute_provider", executes)
    return ran


def _go(db, **fields):
    return asyncio.run(run_mod.execute_task(
        db, RunRequest(text="tidy my notes", interactive=True, **fields)))


def _row(db, trace):
    return db.execute("SELECT status, mode, plan_approved FROM runs WHERE trace_id = ?",
                      (trace,)).fetchone()


def test_plan_mode_stops_on_the_plan_before_anything_runs(db, executed):
    outcome = _go(db, mode="plan")

    assert outcome.status == "needs_spec" and executed == []
    assert outcome.spec is not None, "the card needs the plan it shows"
    row = _row(db, outcome.trace_id)
    assert (row["status"], row["mode"], row["plan_approved"]) == ("needs_spec", "plan", 0)


def test_an_approved_plan_runs_inside_policy(db, executed):
    outcome = _go(db, mode="plan", plan_approved=True)

    assert outcome.status == "ok" and executed == [1]
    row = _row(db, outcome.trace_id)
    assert (row["mode"], row["plan_approved"]) == ("plan", 1), "the approval is on the record"


@pytest.mark.parametrize("fields", [{}, {"mode": "act"}, {"mode": "ask"}])
def test_no_other_mode_stops_for_a_plan(db, executed, fields):
    outcome = _go(db, **fields)

    assert outcome.status == "ok" and executed == [1]


@pytest.mark.parametrize("fields", [{"job": "nightly"}, {"unattended": True},
                                    {"interactive": False}])
def test_nobody_waiting_means_no_plan_to_approve(db, executed, fields):
    """A job or an unattended run cannot answer a card; Plan does not park it for ever."""
    request = {"text": "tidy my notes", "interactive": True, "mode": "plan", **fields}
    outcome = asyncio.run(run_mod.execute_task(db, RunRequest(**request)))

    assert outcome.status == "ok" and executed == [1]


def test_the_mode_crosses_the_wire_to_the_room_and_back():
    request = RunRequest(text="x", mode="plan", plan_approved=True)

    assert RunRequest.from_dict(request.to_dict()) == request
