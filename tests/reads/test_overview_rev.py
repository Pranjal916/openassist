"""The Overview's `live` revision moves when the bus's live topics change, and only then (`core/views/reads/overview_rev.py`)."""

from __future__ import annotations

import pytest

from core.agent.loop import runbus
from core.views.reads import contributed, push


@pytest.fixture(autouse=True)
def _a_clean_bus():
    runbus._reset_for_tests()
    yield
    runbus._reset_for_tests()


def live(conn) -> str:
    return push.revisions(conn)["live"]


def test_the_revision_is_one_the_stream_carries_beside_the_fixed_ones(db_conn):
    assert "live" in contributed.registered_revisions() and "live" not in contributed.CORE_REVISIONS
    assert live(db_conn) == live(db_conn)


def test_it_moves_when_a_run_starts_its_model_call_ends_a_tool_begins_and_the_run_ends(db_conn):
    quiet = live(db_conn)
    runbus.register("t1")
    started = live(db_conn)
    runbus.publish("t1", "routed", {"model": "m"})
    routed = live(db_conn)
    runbus.publish("t1", "tool_started", runbus.tool_started_frame("t1", "c1", "mcp__gmail__search_messages"))
    in_a_tool = live(db_conn)
    runbus.publish("t1", "tool_started", runbus.tool_started_frame("t1", "c2", "web_fetch"))
    another_tool = live(db_conn)
    runbus.publish("t1", "span", {"kind": "tool_call", "span_id": "c2", "trace_id": "t1"})
    landed = live(db_conn)
    assert len({quiet, started, routed, in_a_tool, another_tool, landed}) == 6
    runbus.publish("t1", "done", {"trace_id": "t1"})
    assert live(db_conn) == quiet, "a run that ended is no longer live"


def test_it_does_not_move_on_each_piece_of_one_answers_text(db_conn):
    runbus.register("t1")
    runbus.publish("t1", "routed", {"model": "m"})
    runbus.publish("t1", "delta", {"text": "a"})
    first = live(db_conn)
    runbus.publish("t1", "delta", {"text": "b"})
    runbus.publish("t1", "delta", {"text": "c"})
    assert live(db_conn) == first


def test_it_tells_two_runs_apart_whichever_order_they_began_in(db_conn):
    runbus.register("a")
    runbus.register("b")
    runbus.publish("b", "routed", {"model": "m"})
    one = live(db_conn)
    runbus._reset_for_tests()
    runbus.register("b")
    runbus.register("a")
    runbus.publish("b", "routed", {"model": "m"})
    assert live(db_conn) == one


def test_a_bus_that_cannot_be_read_costs_this_key_and_no_other(db_conn, monkeypatch):
    def broken():
        raise RuntimeError("the bus is gone")

    monkeypatch.setattr(runbus, "live_topics", broken)
    got = push.revisions(db_conn)
    assert "live" not in got and got["runs"]
