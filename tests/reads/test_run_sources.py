"""The sources of a run, read from the numbers stored beside each result (`core/views/reads/citations.py`, `GET
/api/v1/runs/{id}/sources`)."""

from __future__ import annotations

from fastapi.testclient import TestClient

from core.db.events import SqliteEventSink
from core.views.reads.citations import SAYS_CAP, sources_of
from core.types import Caps, Event
from tests.doubles import fresh_db

T0 = 1_000_000
RUN = "t-sources"


def _call(span: str, tool: str, *, allowed: int = 1, status: str = "ok", says: str = "",
          about: str = "", source: int | None = None) -> Event:
    return Event(trace_id=RUN, span_id=span, kind="tool_call", ts=T0, tool=tool, allowed=allowed,
                 status=status, latency_ms=3, input_summary=about, says=says, source=source)


def _run(conn) -> SqliteEventSink:
    sink = SqliteEventSink(conn)
    sink.start_run(RUN, "triage my mail", "work", "cheap", "provider:custom", Caps(), T0,
                   raw_prompt="triage my mail", model="stub-large")
    return sink


def test_only_a_numbered_call_is_a_source_and_its_stored_number_is_served(tmp_path):
    conn = fresh_db(tmp_path / "m.db")
    sink = _run(conn)
    for event in (_call("a", "mcp__google-workspace__get_message", says="Kim: forms by Friday", about="get_message kim",
                        source=1),
                  _call("b", "mcp__google-workspace__get_message", status="error", says="mail is down"),
                  _call("c", "bash", allowed=0, status="denied", says="Denied by policy"),
                  _call("d", "memory_write", allowed=0, status="needs_approval"),
                  _call("e", "memory_read", says="(memory/a.md) alpha", about="memory/a.md", source=2)):
        sink.emit(event)

    got = sources_of(conn, RUN)

    assert got["trace_id"] == RUN
    assert [(s["n"], s["span_id"]) for s in got["sources"]] == [(1, "a"), (2, "e")]
    first, second = got["sources"]
    assert (first["plugin"], first["tool"], first["about"]) == (
        "google-workspace", "get_message", "get_message kim")
    assert first["says"] == "Kim: forms by Friday" and first["truncated"] is False
    assert (second["plugin"], second["tool"]) == (None, "memory_read")


def test_a_result_that_said_nothing_is_still_a_source_and_a_run_from_before_numbers_has_none(tmp_path):
    conn = fresh_db(tmp_path / "m.db")
    sink = _run(conn)
    sink.emit(_call("old", "memory_read", says="written before migration 123"))
    assert sources_of(conn, RUN)["sources"] == []
    sink.emit(_call("quiet", "mcp__mail__list_labels", says="", source=1))

    [only] = sources_of(conn, RUN)["sources"]

    assert (only["n"], only["span_id"], only["says"]) == (1, "quiet", "")


def test_rows_that_share_a_span_id_keep_their_own_numbers(tmp_path):
    """A local server numbers each reply's calls from `call_0` (migration 094): the join is on the event row, not the span."""
    conn = fresh_db(tmp_path / "m.db")
    sink = _run(conn)
    for n, says in ((2, "second"), (1, "first")):
        sink.emit(_call("call_0", "memory_read", says=says, source=n))

    assert [(s["n"], s["says"]) for s in sources_of(conn, RUN)["sources"]] == [(1, "first"), (2, "second")]


def test_a_long_result_is_cut_and_says_so(tmp_path):
    conn = fresh_db(tmp_path / "m.db")
    _run(conn).emit(_call("a", "mcp__docs__fetch", says="x" * (SAYS_CAP + 10), source=1))

    [only] = sources_of(conn, RUN)["sources"]

    assert len(only["says"]) == SAYS_CAP and only["truncated"] is True


def test_a_run_nobody_saw_is_none_and_a_run_without_calls_has_no_sources(tmp_path):
    conn = fresh_db(tmp_path / "m.db")
    assert sources_of(conn, "never-ran") is None
    _run(conn)
    assert sources_of(conn, RUN)["sources"] == []


def test_the_route_answers_the_sources_and_404s_an_unknown_run(tmp_path, monkeypatch):
    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    _run(conn).emit(_call("a", "mcp__mail__get_message", says="Dana needs a yes or no", source=1))
    conn.close()
    client = TestClient(create_app(path))

    got = client.get(f"/api/v1/runs/{RUN}/sources")

    assert got.status_code == 200
    assert [(s["n"], s["plugin"], s["says"]) for s in got.json()["sources"]] == [
        (1, "mail", "Dana needs a yes or no")]
    assert client.get("/api/v1/runs/never-ran/sources").status_code == 404
