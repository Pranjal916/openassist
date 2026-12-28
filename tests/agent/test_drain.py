"""The agent's drain on its stop signal (`runbus.drain`, `core.cell.app`), on a fake clock: a turn that ends inside it completes, one that
outlives it is stopped with the restart's sentence, one still going at the deadline is closed by the next boot's sweep with the same
sentence, a parked run keeps its card, and a new turn, task or resume during the drain is refused as `restarting`."""

from __future__ import annotations

import json
import threading
import urllib.error
from io import BytesIO
from pathlib import Path

import pytest
import uvicorn
import yaml
from fastapi import FastAPI
from fastapi.testclient import TestClient

from core.agent.loop import reap as reap_mod
from core.agent.loop import relay as relay_mod
from core.agent.loop import runbus
from core.cell import api as cell_api
from core.cell import app as cell_app
from core.clients import cell as cell_client
from core.runs import cancel as cancel_mod
from core.runs import stopfacts
from core.util import hops
from tests.doubles import fresh_db

REPO = Path(__file__).resolve().parents[2]


@pytest.fixture(autouse=True)
def _fresh_bus():
    runbus._reset_for_tests()
    yield
    runbus._reset_for_tests()


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    yield path, conn
    conn.close()


def _running(conn, trace_id: str, status: str = "running") -> None:
    runbus.queue_run(conn, None, trace_id)
    with conn:
        conn.execute("UPDATE runs SET status = ? WHERE trace_id = ?", (status, trace_id))
    runbus.register(trace_id)


class _Clock:
    """`clock` and `sleep` for `drain`: a sleep moves time on, then runs what the test says happens at that time."""

    def __init__(self, on_tick=lambda now: None):
        self.now, self.on_tick, self.slept = 0.0, on_tick, 0.0

    def __call__(self) -> float:
        return self.now

    def sleep(self, seconds: float) -> None:
        self.now += seconds
        self.slept += seconds
        self.on_tick(self.now)


def _end(trace_id: str, status: str = "ok") -> None:
    runbus.publish(trace_id, "done", {"trace_id": trace_id, "status": status})


def test_a_turn_that_ends_inside_the_drain_completes_and_nothing_is_stopped(db):
    path, conn = db
    _running(conn, "t-quick")
    clock = _Clock(lambda now: _end("t-quick") if now >= 20 and runbus.in_flight() else None)
    said = runbus.drain(path, clock=clock, sleep=clock.sleep)
    assert said == {"stopped": [], "left": []}
    assert clock.slept < runbus.DRAIN_S, "the drain ends when the work does, not at its cap"
    assert not cancel_mod.requested(conn, "t-quick")


def test_a_turn_that_outlives_the_drain_is_stopped_as_stop_does_and_says_the_restart(db):
    path, conn = db
    _running(conn, "t-long")
    stopped_at: list[float] = []

    def tick(now):
        # The loop reads the stop at its next step boundary, two seconds later, and ends `cancelled`.
        if cancel_mod.requested(conn, "t-long"):
            stopped_at.append(now)
            if now - stopped_at[0] >= 2 and runbus.in_flight():
                _end("t-long", "cancelled")

    clock = _Clock(tick)
    said = runbus.drain(path, clock=clock, sleep=clock.sleep)
    assert said == {"stopped": ["t-long"], "left": []}
    assert stopped_at[0] >= runbus.DRAIN_S, "the stop comes only after the full wait"
    row = conn.execute("SELECT cancel_requested_by FROM runs WHERE trace_id = 't-long'").fetchone()
    assert row["cancel_requested_by"] == cancel_mod.BY_RESTART
    facts = stopfacts.collect(conn, "t-long", cut=[], let_finish=[])
    assert stopfacts.words(facts) == "Stopped: the assistant restarted for an update."


def test_a_turn_still_going_past_the_deadline_is_closed_by_the_next_boots_sweep_with_the_restarts_sentence(db):
    path, conn = db
    _running(conn, "t-stuck")
    clock = _Clock()
    said = runbus.drain(path, clock=clock, sleep=clock.sleep)
    assert said == {"stopped": ["t-stuck"], "left": ["t-stuck"]}
    assert clock.slept == pytest.approx(runbus.DRAIN_S + runbus.STOP_S, abs=1)
    # The process ends; the next agent's boot sweep reaps the run as it reaps any run a dead process held.
    assert reap_mod.close_run(conn, "t-stuck", "the agent restarted", explain=False) == cancel_mod.STATUS
    row = conn.execute("SELECT status, output FROM runs WHERE trace_id = 't-stuck'").fetchone()
    assert row["status"] == "cancelled"
    assert row["output"].startswith(cancel_mod.RESTARTED) and "Stopped by you" not in row["output"]


def test_an_owners_stop_that_a_dead_process_never_saw_still_says_the_owner(db):
    _, conn = db
    _running(conn, "t-owner")
    cancel_mod.request(conn, "t-owner")
    assert cancel_mod.settle_orphaned_stop(conn, "t-owner")
    output = conn.execute("SELECT output FROM runs WHERE trace_id = 't-owner'").fetchone()["output"]
    assert output == cancel_mod.stopped_underneath_a_dead_process()


def test_a_parked_run_keeps_its_card_through_a_restart(db):
    _, conn = db
    _running(conn, "t-parked", status="needs_approval")
    assert not cancel_mod.stop_for_restart(conn, "t-parked")
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 't-parked'").fetchone()["status"] == "needs_approval"


def test_an_owners_stop_already_on_the_row_stays_the_owners(db):
    _, conn = db
    _running(conn, "t-both")
    cancel_mod.request(conn, "t-both")
    assert not cancel_mod.stop_for_restart(conn, "t-both")
    assert conn.execute("SELECT cancel_requested_by FROM runs WHERE trace_id = 't-both'").fetchone()[0] == "owner"


@pytest.fixture
def door(monkeypatch):
    monkeypatch.setenv(cell_api.CELL_TOKEN_ENV, "drain-test-token")
    app = FastAPI()
    cell_api.mount(app)
    with TestClient(app) as client:
        yield client


@pytest.mark.parametrize("route, body", [
    ("/turn", {"request": {"text": "hi"}}),
    ("/job", {"job": "brief", "trace_id": "t"}),
    ("/resume", {"trace_id": "t"}),
])
def test_new_work_during_the_drain_is_refused_as_restarting_before_anything_starts(door, route, body):
    runbus.begin_drain()
    answer = door.post(route, json=body, headers={"Authorization": "Bearer drain-test-token"})
    assert answer.status_code == 503
    assert answer.json()["detail"] == {"reason": "restarting", "says": cancel_mod.REFUSED_RESTARTING}
    assert runbus.in_flight() == []


def test_the_console_reads_the_refusal_as_a_restart_and_says_it_plainly(db, monkeypatch):
    path, conn = db
    body = json.dumps({"detail": {"reason": "restarting", "says": cancel_mod.REFUSED_RESTARTING}}).encode()

    def refused(*_a, **_k):
        raise urllib.error.HTTPError("http://agent/turn", 503, "Service Unavailable", {}, BytesIO(body))

    monkeypatch.setattr(cell_client.urllib.request, "urlopen", refused)
    with pytest.raises(cell_client.CellRestarting) as caught:
        cell_client.post_turn({"text": "hi"}, capability="cap")
    assert isinstance(caught.value, cell_client.CellUnavailable), "nothing ran: every caller treats it as work never taken"

    runbus.queue_run(conn, None, "t-refused")
    runbus.register("t-refused")
    from concurrent.futures import Future
    future: Future = Future()
    relay_mod._the_room_never_took_it(path, "t-refused", caught.value, future)
    name, frame = runbus.terminal_frame("t-refused")
    assert (name, frame["reason"], frame["output"]) == ("done", "restarting", cancel_mod.REFUSED_RESTARTING)
    row = conn.execute("SELECT status, output FROM runs WHERE trace_id = 't-refused'").fetchone()
    assert (row["status"], row["output"]) == ("error", cancel_mod.REFUSED_RESTARTING)


def test_any_other_503_stays_a_refusal():
    assert cell_client._restarting(503, json.dumps({"detail": "busy"})) is None
    assert cell_client._restarting(500, json.dumps({"detail": {"reason": "restarting"}})) is None


def test_the_drain_and_the_close_fit_inside_the_agents_stop_grace():
    grace = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))["services"]["agent"]["stop_grace_period"]
    assert grace.endswith("s")
    assert runbus.DRAIN_S == 60.0, "the spec's drain: a minute for running work"
    assert runbus.DRAIN_S + runbus.STOP_S + cell_app.CLOSE_S < float(grace[:-1]), (grace, runbus.DRAIN_S, runbus.STOP_S, cell_app.CLOSE_S)


def test_the_server_keeps_serving_while_the_work_before_shutdown_runs():
    """uvicorn closes its socket before the lifespan's shutdown, so the drain runs on the signal, with the server still up, and only then
    lets the shutdown begin."""
    began, release = threading.Event(), threading.Event()
    seen: list[bool] = []
    server = None

    def work():
        seen.append(server.should_exit)
        began.set()
        release.wait(5)

    server = hops.server_for(uvicorn.Config(FastAPI()), work)
    server.handle_exit(15, None)
    assert began.wait(5)
    assert seen == [False] and not server.should_exit, "still serving while the drain runs"
    release.set()
    for thread in threading.enumerate():
        if thread.name == "before-shutdown":
            thread.join(5)
    assert server.should_exit, "the shutdown begins once the drain is over"


def test_a_chat_app_is_told_to_send_again_and_a_restarts_stop_says_the_restart():
    from core.channels.app.render import STOPPED, final_text

    refused = {"status": "error", "output": cancel_mod.REFUSED_RESTARTING, "reason": "restarting"}
    assert final_text("done", refused) == cancel_mod.REFUSED_RESTARTING and "Send it again in a minute" in final_text("done", refused)
    facts = {"cut": [], "let_finish": [], "children": 0, "restart": True}
    assert final_text("done", {"status": "cancelled", "output": "Half", "stopped": {**facts, "says": stopfacts.words(facts)}}) \
        == f"Half\n\n{cancel_mod.RESTARTED}"
    assert final_text("done", {"status": "cancelled", "output": "Half", "stopped": {"says": "Stopped. Killed a running command."}}) \
        == f"Half\n\n{STOPPED}", "an owner's stop reads as it did"
