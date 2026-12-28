"""A run's parked line and what the sentinel refused it, on `GET /runs/{trace_id}` ("What is stored where")."""

from __future__ import annotations

import json
import time

from core.types import now_ms
from tests.security.parks_world import *  # noqa: F403
from tests.security.parks_world import World, world  # noqa: F401  (the fixture)

# ruff: noqa: F405


def audit_line(world: World, **fields) -> None:
    """A line the sentinel would have written: the agent has no mount of this file."""
    record = {"ts_ms": now_ms(), "trace_id": TRACE, "span_id": "toolu_x", "tool": "web_search", "decision": "deny", "rule": "private-data",
              "reason": "this search carries an SSN, and this run has nobody to ask, so it is refused rather than held",
              "principal": "task:nightly", **fields}
    day = time.strftime("%Y%m%d", time.gmtime(record["ts_ms"] / 1000))
    with (world.dir.parent / f"gateway-{day}.jsonl").open("a") as handle:
        handle.write(json.dumps(record, separators=(",", ":")) + "\n")


def parked_event(world: World, trace: str = TRACE, span: str = SPAN) -> None:
    world.conn.execute("INSERT INTO events (trace_id, span_id, ts, kind, tool, allowed, status) VALUES (?,?,?,?,?,?,?)",
                       (trace, span, now_ms(), "tool_call", TOOL, 0, "parked"))
    world.conn.commit()


def test_finished_with_a_park_reads_parked(world):
    park = world.park()
    world.card(park)
    world.park(span="toolu_two", args={"to": "two@example.com"})
    world.run(status="ok")
    parked_event(world)
    run = world.client.get(f"/api/v1/runs/{TRACE}").json()
    assert run["parked"] == {"open": 2, "total": 2, "line": "Finished · 2 steps parked for you"}
    listed = [r for r in world.client.get("/api/v1/runs").json()["items"] if r["trace_id"] == TRACE][0]
    assert listed["parked_open"] == 2


def test_one_step_reads_in_the_singular(world):
    world.card(world.park())
    world.run(status="ok")
    assert world.client.get(f"/api/v1/runs/{TRACE}").json()["parked"]["line"] == "Finished · 1 step parked for you"


def test_the_line_in_history_once_the_cards_are_dealt_with(world):
    park = world.park()
    card = world.card(park)
    world.run(status="ok")
    parked_event(world)
    assert world.decide(card, {"decision": "deny"}).status_code == 200
    (world.dir / f"{park.id}.json").unlink()                 # the sentinel closed it
    assert world.client.get(f"/api/v1/runs/{TRACE}").json()["parked"] == {"open": 0, "total": 1, "line": "Finished · 1 card parked"}


def test_a_run_that_is_not_a_tasks_has_no_line_and_a_forged_event_cannot_make_one(world):
    world.run("chat-1", status="ok")
    parked_event(world, "chat-1", "s")
    assert world.client.get("/api/v1/runs/chat-1").json()["parked"] == {"open": 0, "total": 0, "line": ""}
    world.run(status="running")
    world.card(world.park())
    assert world.client.get(f"/api/v1/runs/{TRACE}").json()["parked"]["line"] == "", "no 'Finished' over a run that is still going"


def test_a_refused_private_read_shows_on_the_run_page(world):
    """From the sentinel's own line, so a model that says nothing cannot hide it; never parked."""
    world.run(status="ok")
    audit_line(world)
    audit_line(world, trace_id="task-leg:another-night", span_id="toolu_y")
    run = world.client.get(f"/api/v1/runs/{TRACE}").json()
    assert run["refused"]["private"] == 1 and run["refused"]["count"] == 1
    (item,) = run["refused"]["items"]
    assert item["kind"] == "private" and item["tool"] == "web_search" and item["task"] == "nightly" and "SSN" in item["why"]
    assert "123-45" not in json.dumps(run["refused"])


def test_a_run_with_nothing_refused_says_so_with_zeroes_not_a_missing_key(world):
    world.run(status="ok")
    refused = world.client.get(f"/api/v1/runs/{TRACE}").json()["refused"]
    assert (refused["count"], refused["private"], refused["bounds"], refused["items"]) == (0, 0, 0, [])


def test_a_parked_run_does_not_print_the_models_claim_that_the_step_happened(world):
    """The run ended `ok` and its last words, the model's."""
    park = world.park()
    card = world.card(park)
    world.run(status="ok")
    world.conn.execute("UPDATE runs SET output = ? WHERE trace_id = ?", ("The file has been created with the content you asked for.", TRACE))
    world.conn.commit()
    listed = next(r for r in world.client.get("/api/v1/runs").json()["items"] if r["trace_id"] == TRACE)
    detail = world.client.get(f"/api/v1/runs/{TRACE}").json()
    for output in (listed["output"], detail["output"]):
        assert output == "1 step parked for you. It has not run.", output
    assert world.decide(card, {"decision": "deny"}).status_code == 200
    (world.dir / f"{park.id}.json").unlink()
    after = world.client.get(f"/api/v1/runs/{TRACE}").json()["output"]
    assert after == "1 step parked for you, since decided. The card says how it ended." and "created" not in after


def test_a_run_still_going_with_a_step_waiting_says_so_and_not_that_it_ran_and_said_nothing(world):
    """Today's card for a task read "Running" and "It ran and said nothing" while its step sat parked for the owner."""
    world.run(status="running")
    listed = lambda: next(r for r in world.client.get("/api/v1/runs").json()["items"] if r["trace_id"] == TRACE)      # noqa: E731
    assert listed()["output"] in (None, "") and listed()["parked_open"] == 0, "nothing waits yet: its own words"
    world.card(world.park())
    assert listed()["parked_open"] == 1 and listed()["output"] == "1 step parked for you. It has not run."
    assert world.client.get(f"/api/v1/runs/{TRACE}").json()["output"] == "1 step parked for you. It has not run."


def test_a_run_that_parked_nothing_keeps_its_own_words(world):
    world.run("chat-2", status="ok")
    world.conn.execute("UPDATE runs SET output = ? WHERE trace_id = ?", ("All done.", "chat-2"))
    world.run(status="ok")
    world.conn.execute("UPDATE runs SET output = ? WHERE trace_id = ?", ("Checked three folders.", TRACE))
    world.conn.commit()
    assert world.client.get("/api/v1/runs/chat-2").json()["output"] == "All done."
    assert world.client.get(f"/api/v1/runs/{TRACE}").json()["output"] == "Checked three folders."
