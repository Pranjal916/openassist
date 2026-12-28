"""WHAT WAITS ON THE OWNER, from one function (`core/views/reads/waiting.py`): the cards (`GET /approvals`)."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db.events import SqliteEventSink
from core.views.reads import overview, waiting
from core.sessions import store as sessions_mod
from core.types import Caps
from tests.doubles import fresh_db

NOW = 1_800_000_000_000
MIN = 60_000
TOKEN = "the-owners-bearer-not-a-real-secret"
SPEC = {"goal": "find the duplicate files", "raw": "plan how to find duplicate files", "target_namespace": "memory", "steps": [{"text": "list the folder"}]}


@pytest.fixture
def conn(tmp_path):
    c = fresh_db(tmp_path / "openassist.db")
    yield c
    c.close()


def held(conn, trace, *, session=None, spec=SPEC, status="needs_spec", started=NOW - 90 * MIN, parent=None, prompt="Plan, without running anything, how to find duplicate files"):
    SqliteEventSink(conn).start_run(trace, prompt, "work", "cheap", "provider:custom", Caps(), started, model="m", raw_prompt=prompt)
    SqliteEventSink(conn).finish_run(trace, status, started + MIN, "Waiting on your approval of the plan. Nothing has run.")
    with conn:
        conn.execute("UPDATE runs SET compiled_spec = ?, conversation_id = ?, parent_trace_id = ?, depth = ? WHERE trace_id = ?",
                     (json.dumps(spec) if spec is not None else None, session, parent, 1 if parent else 0, trace))


def titled(conn, title):
    session = sessions_mod.create(conn, title=title)
    return session.id


def test_a_run_held_on_its_plan_is_waiting_on_you_and_says_which_conversation_and_how_long(conn):
    session = titled(conn, "Backup retention fix")
    held(conn, "plan-1", session=session)
    [one] = waiting.held_plans(conn)
    assert one == {"kind": "plan", "trace_id": "plan-1", "session_id": session, "title": "Backup retention fix", "since_ms": NOW - 89 * MIN, "card": True}


def test_a_plan_with_no_title_of_its_conversation_is_named_by_what_was_asked(conn):
    held(conn, "plan-1", session=None)
    assert waiting.held_plans(conn)[0]["title"] == "Plan, without running anything, how to find duplicate files"


@pytest.mark.parametrize("spec", [None, {"goal": 7, "bogus": True}])
def test_a_plan_that_can_no_longer_be_drawn_is_still_waiting_and_says_it_has_no_card(conn, spec):
    held(conn, "plan-1", spec=spec)
    [one] = waiting.held_plans(conn)
    assert one["card"] is False and one["trace_id"] == "plan-1"


def test_only_a_run_still_held_on_its_plan_and_started_by_the_owner_is_a_plan_waiting(conn):
    held(conn, "mine")
    held(conn, "answered", status="ok")
    held(conn, "stopped", status="cancelled")
    held(conn, "card", status="needs_approval")
    held(conn, "background", parent="mine")
    assert [p["trace_id"] for p in waiting.held_plans(conn)] == ["mine"]


def test_the_newest_plan_is_first(conn):
    held(conn, "old", started=NOW - 5 * 60 * MIN)
    held(conn, "new", started=NOW - 10 * MIN)
    assert [p["trace_id"] for p in waiting.held_plans(conn)] == ["new", "old"]


def test_the_overview_names_a_held_plan_as_one_and_titles_a_chat_run_by_its_conversation(conn):
    session = titled(conn, "Backup retention fix")
    held(conn, "plan-1", session=session, started=NOW - 20 * MIN)
    held(conn, "card-1", status="needs_approval", started=NOW - 19 * MIN)
    runs = {r["trace_id"]: r for r in overview.live(conn, now=NOW)["runs"]}
    assert runs["plan-1"]["title"] == "Backup retention fix" and runs["plan-1"]["waits_on"] == "plan" and runs["plan-1"]["state"] == "waiting"
    assert "waits_on" not in runs["card-1"], "a run parked on a card is the card's to say"


def test_a_background_run_keeps_its_own_title_not_its_conversations(conn):
    session = titled(conn, "Backup retention fix")
    held(conn, "main", session=session, status="ok", started=NOW - 20 * MIN)
    held(conn, "kid", session=session, status="ok", started=NOW - 19 * MIN, parent="main", prompt="look into the printer")
    runs = {r["trace_id"]: r for r in overview.live(conn, now=NOW)["runs"]}
    assert runs["main"]["title"] == "Backup retention fix" and runs["kid"]["title"] == "look into the printer"


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db = tmp_path / "openassist.db"
    c = fresh_db(db)
    held(c, "plan-1", session=titled(c, "Backup retention fix"))
    c.close()
    client = TestClient(create_app(db))
    client.headers["Authorization"] = f"Bearer {TOKEN}"
    return client


def test_the_plans_route_lists_the_plans_waiting_and_the_agent_holds_no_key_to_it(api):
    got = api.get("/api/v1/waiting/plans")
    assert got.status_code == 200 and [p["trace_id"] for p in got.json()] == ["plan-1"] and got.json()[0]["kind"] == "plan"
    assert api.get("/api/v1/waiting/plans", headers={"Authorization": ""}).status_code == 401
    assert api.get("/api/v1/approvals", params={"state": "pending"}).json() == [], "a plan is no card: the queue keeps to cards"


def test_rejecting_a_plan_that_cannot_be_drawn_closes_it_and_it_stops_waiting(api):
    reply = api.post("/api/v1/runs/plan-1/cancel", json={"reason": "plan-rejected"})
    assert reply.status_code in (200, 202), reply.text
    assert api.get("/api/v1/waiting/plans").json() == []


def test_a_plan_nobody_answered_for_a_day_expires_and_stops_counting(conn):
    """A "1 needs you" count once included a plan held days before (`GET /waiting/plans` has no clock)."""
    from core.security import approvals as approvals_mod

    held(conn, "old", started=NOW - 26 * 60 * MIN)
    held(conn, "new", started=NOW - 60 * MIN)
    approvals_mod.expire_stale(conn, now=NOW)
    assert [plan["trace_id"] for plan in waiting.held_plans(conn)] == ["new"]
    row = conn.execute("SELECT status, output FROM runs WHERE trace_id = 'old'").fetchone()
    assert row["status"] == "error" and "nothing ran" in row["output"]
