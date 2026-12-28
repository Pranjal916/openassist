"""`GET /events` carries where a tool call ran — `box` and `isolated` off `tool_outputs`."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db
from core.db.events import SqliteEventSink
from core.types import Event, now_ms

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

BOX = "a1b2c3d4e5f60718"


@pytest.fixture
def events(tmp_path):
    path = tmp_path / "ev.db"
    conn = fresh_db(path)
    sink = SqliteEventSink(conn)
    t = now_ms()
    sink.emit(Event(trace_id="t", span_id="boxed", kind="tool_call", tool="bash", ns="work",
                    ts=t, says="ok", isolated=True, box=BOX))
    sink.emit(Event(trace_id="t", span_id="compose", kind="tool_call", tool="bash", ns="work",
                    ts=t + 1, says="ok", isolated=False))
    sink.emit(Event(trace_id="t", span_id="plain", kind="tool_call", tool="memory_search",
                    ns="work", ts=t + 2, says="ok"))
    sink.emit(Event(trace_id="t", span_id="m", kind="model_call", model="x", ns="work",
                    ts=t + 3))
    conn.close()
    got = TestClient(create_app(path)).get("/api/v1/events?limit=50").json()["events"]
    return {e["span_id"]: e for e in got}


def test_a_boxed_call_carries_its_box_and_isolated(events):
    assert events["boxed"]["box"] == BOX and events["boxed"]["isolated"] is True


def test_a_compose_lane_call_says_not_isolated_and_names_no_box(events):
    assert events["compose"]["isolated"] is False
    assert "box" not in events["compose"]


def test_a_call_that_made_no_claim_and_a_model_call_carry_neither(events):
    for span in ("plain", "m"):
        assert "box" not in events[span] and "isolated" not in events[span]


def test_the_lookup_is_a_key_search_not_a_table_scan(tmp_path):
    """Activity refetches /events on every event of a live run."""
    from core.views.reads import toolwhere

    conn = fresh_db(tmp_path / "plan.db")
    sql, params = toolwhere.where_query([("t", 1), ("t", 2)])
    plan = " ".join(str(r[3]) for r in conn.execute("EXPLAIN QUERY PLAN " + sql, params))
    assert "SEARCH tool_outputs USING" in plan and "SCAN tool_outputs" not in plan, plan


def test_a_tool_call_with_no_trace_id_is_skipped_not_fatal(tmp_path):
    """No writer emits a `tool_call` row with a NULL `trace_id`."""
    from core.views.reads import toolwhere

    conn = fresh_db(tmp_path / "null.db")
    conn.execute("INSERT INTO tool_outputs (trace_id, event_id, span_id, output, isolated, box) "
                 "VALUES ('t', 1, 's', 'ok', 1, ?)", (BOX,))
    events = [
        {"kind": "tool_call", "trace_id": None, "id": 9},
        {"kind": "tool_call", "trace_id": "t", "id": 1},
    ]
    toolwhere.where_for_events(conn, events)
    assert "box" not in events[0] and "isolated" not in events[0]
    assert events[1]["box"] == BOX and events[1]["isolated"] is True
