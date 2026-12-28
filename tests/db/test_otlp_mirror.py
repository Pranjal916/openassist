"""The OTLP mirror: committed `events` rows reach a collector as spans, once, off the hot path."""

from __future__ import annotations

import json
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest

from core.db import migrate as migrations
from core.db import otlp_mirror
from core.db.events import SqliteEventSink
from core.runs.cancel import UNSETTLED
from core.types import Caps, Event

T0 = 1_800_000_000_000
KNOBS = {"poll_seconds": 5, "batch_rows": 100, "settle_seconds": 60,
         "hold_max_seconds": 600, "timeout_seconds": 2, "backoff_max_seconds": 300}
SECRET = "sk-live-0123456789abcdefABCDEF"


class Receiver:
    def __init__(self):
        self.bodies: list[dict] = []
        self.paths: list[str] = []
        self.code = 200
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):                                           # noqa: N802
                body = self.rfile.read(int(self.headers.get("Content-Length", 0)))
                outer.paths.append(self.path)
                if outer.code < 300:
                    outer.bodies.append(json.loads(body))
                self.send_response(outer.code)
                self.send_header("Content-Length", "0")
                self.end_headers()

            def log_message(self, *a):
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_port}/v1/traces"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def spans(self) -> list[dict]:
        return [s for b in self.bodies for rs in b["resourceSpans"]
                for ss in rs["scopeSpans"] for s in ss["spans"]]

    def raw(self) -> str:
        return json.dumps(self.bodies)


@pytest.fixture
def receiver():
    r = Receiver()
    yield r
    r.server.shutdown()
    r.server.server_close()


@pytest.fixture
def db(tmp_path) -> Path:
    path = tmp_path / "m.db"
    c = migrations.connect(path)
    migrations.migrate(c)
    c.close()
    return path


@pytest.fixture
def conn(db):
    c = migrations.connect(db)
    yield c
    c.close()


def _run(conn, trace, *, status="ok", started=T0, ended=None, task="plain task"):
    sink = SqliteEventSink(conn)
    sink.start_run(trace, task, "work", "mid", "provider:x", Caps(), started)
    if status != "running":
        sink.finish_run(trace, status, ended or started + 5_000, "an answer")
    return sink


def _row(trace, ts, **kw):
    base = dict(trace_id=trace, span_id="call_0", kind="model_call", ts=ts, provider="ollama",
                model="qwen", tier="mid", tokens_in=10, tokens_out=5, cost=0.125,
                latency_ms=900, ns="work")
    base.update(kw)
    return Event(**base)


def _tailing(db, receiver, now):
    return otlp_mirror.export_once(db, receiver.url, KNOBS, now_ms=now)


def test_an_unset_endpoint_opens_no_socket(db, monkeypatch):
    def refuse(*a, **kw):
        raise AssertionError("a socket was opened with no endpoint set")
    monkeypatch.setattr(socket.socket, "connect", refuse)
    monkeypatch.setattr(socket, "create_connection", refuse)
    assert otlp_mirror.start(db, None, lambda k: 1) is None
    assert otlp_mirror.start(db, "  ", lambda k: 1) is None


def test_a_first_start_exports_what_comes_after_it_and_each_row_once(db, conn, receiver):
    sink = _run(conn, "t-old")
    sink.emit(_row("t-old", T0 + 1_000))
    assert _tailing(db, receiver, T0 + 10_000_000) == 0
    assert receiver.bodies == [], "the history before the first start is not replayed"

    sink = _run(conn, "t-new", started=T0 + 20_000)
    sink.emit(_row("t-new", T0 + 21_000))
    sink.emit(_row("t-new", T0 + 22_000, span_id="call_0", kind="tool_call", tool="search",
                   model=None, provider=None))
    assert _tailing(db, receiver, T0 + 10_000_000) == 2
    names = sorted(s["name"] for s in receiver.spans())
    assert names == ["chat qwen", "execute_tool search", "invoke_workflow"]
    # a restart is a fresh call reading the table: nothing goes out twice
    assert _tailing(db, receiver, T0 + 10_000_000) == 0
    assert len(receiver.spans()) == 3
    assert receiver.paths == ["/v1/traces"]
    sink.emit(_row("t-new", T0 + 23_000))
    assert _tailing(db, receiver, T0 + 10_000_000) == 1
    assert len(receiver.spans()) == 4


@pytest.mark.parametrize("code", [500, 400])
def test_a_refusal_leaves_the_cursor_in_place_and_the_rows_go_out_later(db, conn, receiver, code):
    _tailing(db, receiver, T0)
    sink = _run(conn, "t1")
    sink.emit(_row("t1", T0 + 1_000))
    receiver.code = code
    with pytest.raises(Exception):
        _tailing(db, receiver, T0 + 10_000_000)
    receiver.code = 200
    assert _tailing(db, receiver, T0 + 10_000_000) == 1
    assert len([s for s in receiver.spans() if s["name"] == "chat qwen"]) == 1


def test_a_refused_connection_leaves_the_cursor_in_place(db, conn, receiver):
    _tailing(db, receiver, T0)
    sink = _run(conn, "t1")
    sink.emit(_row("t1", T0 + 1_000))
    dead = f"http://127.0.0.1:{_free_port()}/v1/traces"
    with pytest.raises(Exception):
        otlp_mirror.export_once(db, dead, KNOBS, now_ms=T0 + 10_000_000)
    assert _tailing(db, receiver, T0 + 10_000_000) == 1


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_planted_secrets_in_text_columns_never_leave(db, conn, receiver):
    _tailing(db, receiver, T0)
    sink = _run(conn, "t-secret", task=f"task {SECRET}")
    sink.emit(_row("t-secret", T0 + 1_000, kind="tool_call", tool="bash", span_id="toolu_9",
                   input_summary=f"bash: echo {SECRET}", says=f"output {SECRET}",
                   tool_input={"command": f"echo {SECRET}"}))
    assert _tailing(db, receiver, T0 + 10_000_000) >= 1
    assert receiver.spans()
    assert SECRET not in receiver.raw()
    assert "plain" not in receiver.raw() and "an answer" not in receiver.raw()


def test_a_span_ends_at_ts_and_starts_one_latency_before_it(db, conn, receiver):
    _tailing(db, receiver, T0)
    sink = _run(conn, "t-time", started=T0 + 100, ended=T0 + 9_000)
    sink.emit(_row("t-time", T0 + 5_000, latency_ms=900, cost=0.0375))
    conn.execute("UPDATE events SET overhead = 1, purpose = 'judge' WHERE trace_id = 't-time'")
    conn.commit()
    _tailing(db, receiver, T0 + 10_000_000)
    span = next(s for s in receiver.spans() if s["name"] == "chat qwen")
    assert int(span["endTimeUnixNano"]) == (T0 + 5_000) * 1_000_000
    assert int(span["startTimeUnixNano"]) == (T0 + 4_100) * 1_000_000
    attrs = {a["key"]: a["value"] for a in span["attributes"]}
    assert attrs["openassist.cost.usd"] == {"doubleValue": 0.0375}
    assert attrs["openassist.overhead"] == {"boolValue": True}
    assert attrs["openassist.purpose"] == {"stringValue": "judge"}
    root = next(s for s in receiver.spans() if s["name"] == "invoke_workflow")
    assert span["parentSpanId"] == root["spanId"] and span["traceId"] == root["traceId"]
    assert int(root["startTimeUnixNano"]) == (T0 + 100) * 1_000_000
    assert int(root["endTimeUnixNano"]) == (T0 + 9_000) * 1_000_000


def test_a_running_runs_rows_are_held_until_it_settles_or_the_bounded_age(db, conn, receiver):
    _tailing(db, receiver, T0)
    sink = _run(conn, "t-live", status="running")
    sink.emit(_row("t-live", T0 + 1_000, kind="tool_call", tool="bash", span_id="toolu_1",
                   status="needs_approval"))
    # still running, younger than the hold: nothing goes
    assert _tailing(db, receiver, T0 + 60_000) == 0
    # the audit fold rewrites the row after insert; the run then settles
    conn.execute("UPDATE events SET status = 'ok' WHERE span_id = 'toolu_1'")
    sink.finish_run("t-live", "ok", T0 + 2_000, "done")
    conn.commit()
    # settled, but not yet for the settle margin
    assert _tailing(db, receiver, T0 + 2_000 + 59_000) == 0
    assert _tailing(db, receiver, T0 + 2_000 + 61_000) == 1
    span = next(s for s in receiver.spans() if s["name"] == "execute_tool bash")
    status = {a["key"]: a["value"] for a in span["attributes"]}["openassist.status"]
    assert status == {"stringValue": "ok"}


def test_a_run_that_never_settles_is_released_at_the_hold_max(db, conn, receiver):
    _tailing(db, receiver, T0)
    sink = _run(conn, "t-stuck", status="running")
    sink.emit(_row("t-stuck", T0 + 1_000))
    assert _tailing(db, receiver, T0 + 1_000 + 599_000) == 0
    assert _tailing(db, receiver, T0 + 1_000 + 601_000) == 1


def test_markers_are_skipped_and_the_other_row_shapes_are_exported(db, conn, receiver):
    _tailing(db, receiver, T0)
    sink = _run(conn, "t-shapes")
    sink.emit(_row("t-shapes", T0 + 1_000, kind="model_skip", status="skipped", latency_ms=0))
    # `_stamp_the_resume` and the crash terminal are raw INSERTs, columns left NULL
    conn.execute("INSERT INTO events (trace_id, span_id, kind, ts, latency_ms, status) "
                 "VALUES ('t-shapes', 'r1', 'model_call', ?, 0, 'resumed')", (T0 + 2_000,))
    conn.execute("INSERT INTO events (trace_id, span_id, kind, ts, latency_ms, status) "
                 "VALUES ('t-shapes', 'c1', 'model_call', ?, 3000, 'error')", (T0 + 6_000,))
    conn.commit()
    assert _tailing(db, receiver, T0 + 10_000_000) == 3
    by_name = {s["name"]: s for s in receiver.spans()}
    assert set(by_name) == {"invoke_workflow", "model_skip qwen", "chat"}
    crash = by_name["chat"]
    assert int(crash["endTimeUnixNano"]) - int(crash["startTimeUnixNano"]) == 3_000 * 1_000_000
    assert crash["status"]["code"] == 2


def test_the_unsettled_spelling_is_the_runs_package_s():
    assert otlp_mirror.LIVE == UNSETTLED


def test_a_missing_policy_key_turns_the_mirror_off_without_raising(db, receiver):
    def missing(key):
        raise KeyError(key)
    assert otlp_mirror.start(db, receiver.url, missing) is None


def test_the_started_task_tails_the_table_and_swallows_a_dead_collector(db, conn, receiver):
    import asyncio
    import time

    async def drive():
        knobs = dict(KNOBS, poll_seconds=1, settle_seconds=1)
        task = otlp_mirror.start(db, receiver.url, lambda k: knobs[k[len("otlp_"):]])
        await asyncio.sleep(0.3)                  # the first pass plants the cursor
        now = int(time.time() * 1000)
        sink = _run(conn, "t-live-loop", started=now - 5_000, ended=now - 4_000)
        receiver.code = 503                       # a failing pass is survived, not raised
        sink.emit(_row("t-live-loop", now - 4_500))
        await asyncio.sleep(1.5)
        receiver.code = 200
        for _ in range(60):
            if receiver.spans():
                break
            await asyncio.sleep(0.25)
        assert not task.done()
        task.cancel()

    asyncio.run(drive())
    assert [s["name"] for s in receiver.spans() if s["name"] != "invoke_workflow"] == ["chat qwen"]
