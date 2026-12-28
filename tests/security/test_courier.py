"""The one call the room makes to the door, and the three bearers that cannot open it."""

from __future__ import annotations

import os

import pytest

from core import runtime
from core.security import audit as audit_mod
from tests.doubles import fresh_db

# Every request here carries the bearer it means to; `conftest` injects one otherwise,
# and these assertions are about which bearer opens what.
pytestmark = [pytest.mark.anonymous, pytest.mark.slow]

CELL_TOKEN = "the-shared-cell-bearer-not-a-real-secret"
API_BEARER = "the-doors-own-bearer-not-a-real-secret"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    """The door, with its own database and all three bearers distinct."""
    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_BRAINS_DIR", str(tmp_path / "brains"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", API_BEARER)
    monkeypatch.setenv("OPENASSIST_CELL_TOKEN", CELL_TOKEN)
    monkeypatch.setenv("OPENASSIST_BRIDGE_TOKEN_FILE", str(tmp_path / "bridge_token"))

    # A ledger with something in it: with no audit directory `ingest` executes nothing and every
    # assertion about the fold would pass vacuously.
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    (tmp_path / "audit").mkdir()

    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    _a_held_call(conn, tmp_path / "audit")
    try:
        yield TestClient(create_app(db_path))
    finally:
        conn.close()


def _a_held_call(conn, audit_dir) -> None:
    """One tool call the guard held, in the shape the guard writes it."""
    import json

    from core.db.events import SqliteEventSink
    from core.types import Caps, Event, now_ms

    sink = SqliteEventSink(conn)
    sink.start_run("t1", "do a thing", "work", "cheap", "local", Caps(), now_ms())
    sink.emit(Event(trace_id="t1", span_id="toolu_c", parent_id="turn-1",
                    kind="tool_call", tool="Write", ns="work", allowed=None))
    with (audit_dir / "gateway-20260920.jsonl").open("a") as handle:
        handle.write(json.dumps({
            "ts_ms": now_ms(), "trace_id": "t1", "span_id": "toolu_c", "ns": "work",
            "tool": "Write", "decision": "need_approval",
            "rule": "irreversible-needs-approval", "reason": "it writes"}) + "\n")


def _headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def _stub_live_capability(monkeypatch) -> None:
    """The room holds no standing bearer for this door any more."""
    monkeypatch.setattr("core.security.turn.check_turn",
                        lambda token, **_kw: (token == CELL_TOKEN, "t-1"))


def test_the_courier_files_the_card_for_a_held_call(client, tmp_path, monkeypatch):
    """The whole point, asserted on what moved rather than on a 200."""
    from core.db import migrate as migrations

    _stub_live_capability(monkeypatch)
    answer = client.post("/api/v1/courier/ingest", json={}, headers=_headers(CELL_TOKEN))

    assert answer.status_code == 200, answer.text
    summary = answer.json()
    assert summary.get("approvals") == 1, summary
    assert len(summary.get("new_approvals", [])) == 1, summary

    conn = migrations.connect(tmp_path / "openassist.db")
    try:
        row = conn.execute("SELECT tool, rule FROM approvals WHERE span_id = 'toolu_c'"
                           ).fetchone()
    finally:
        conn.close()
    assert row is not None, "the fold answered 200 and filed no card"
    assert row["tool"] == "Write"


def test_the_courier_refuses_every_other_bearer_this_system_holds(client, monkeypatch):
    assert client.post("/api/v1/courier/ingest", json={}).status_code == 401
    assert client.post("/api/v1/courier/ingest", json={},
                       headers=_headers("nonsense")).status_code == 401
    assert client.post("/api/v1/courier/ingest", json={},
                       headers=_headers(API_BEARER)).status_code == 401


def test_a_live_capability_opens_the_courier_and_an_ended_one_does_not(client, monkeypatch):
    """The agent sends whichever capability it currently holds, checked fresh, never cached."""
    calls = []

    def _stub(token, **_kwargs):
        calls.append(token)
        return (token == "a-live-capability", "t-1" if token == "a-live-capability" else "")

    monkeypatch.setattr("core.security.turn.check_turn", _stub)

    assert client.post("/api/v1/courier/ingest", json={},
                       headers=_headers("a-live-capability")).status_code == 200
    assert client.post("/api/v1/courier/ingest", json={},
                       headers=_headers("an-ended-capability")).status_code == 401
    assert calls == ["a-live-capability", "an-ended-capability"]


def test_the_rooms_bearer_opens_nothing_else(client):
    """The other direction, and the sharper one: a room that could decide an approval or read every note with this bearer would make the whole split a naming convention."""
    assert client.get("/api/v1/sessions", headers=_headers(CELL_TOKEN)).status_code == 401
    assert client.get("/api/v1/approvals", headers=_headers(CELL_TOKEN)).status_code == 401
    # Removed doors answer 404, not 401: a route that is not there cannot be reached by a found credential.
    assert client.post("/api/v1/tools/system_state", json={},
                       headers=_headers(CELL_TOKEN)).status_code == 404
    # And the router that DECIDES one, which is the sharpest thing this bearer must not
    # reach: `approvals` is a read on `router`, the decide routes are on `guarded`.
    assert client.post("/api/v1/approvals/1/decide", json={"decision": "allow"},
                       headers=_headers(CELL_TOKEN)).status_code == 401


def test_no_bearer_at_all_closes_the_door_rather_than_opening_it(client):
    """No standing secret is left to leave unset — a capability is the one thing that opens this door now, so nothing presented and an empty bearer both refuse exactly as a dead or forged one does (`check_turn` is not stubbed here, so the real call fails closed against whatever is or is not listening at `OPENASSIST_GATEWAY_URL`)."""
    assert client.post("/api/v1/courier/ingest", json={}).status_code == 401
    assert client.post("/api/v1/courier/ingest", json={},
                       headers={"Authorization": "Bearer "}).status_code == 401


def _a_run_that_ran_a_tool(tmp_path, trace: str = "t-1") -> None:
    """The event log holds one tool call for `trace`: the evidence a report stands on (`reports.should_report`)."""
    from core.db import migrate as migrations
    from core.db.events import SqliteEventSink
    from core.types import Caps, Event, now_ms

    conn = migrations.connect(tmp_path / "openassist.db")
    try:
        sink = SqliteEventSink(conn)
        sink.start_run(trace, "look into it", "work", "cheap", "local", Caps(), now_ms())
        sink.emit(Event(trace_id=trace, span_id="s-1", parent_id="turn-1", kind="tool_call", tool="memory_read", ns="work", allowed=True))
    finally:
        conn.close()


def _the_answer(**more) -> dict:
    return {"question": "how did it go?", "output": "# What I found\n\n" + "A finding, in words. " * 80, "status": "ok",
            "interactive": True, "ns": "work", "model": "m", **more}


def test_the_courier_files_a_report_for_the_run_the_call_is_made_under(client, tmp_path, monkeypatch):
    """The reports are on a volume only the door mounts, so the room asks for one."""
    from core.proposals import reports

    _stub_live_capability(monkeypatch)
    monkeypatch.setenv("OPENASSIST_REPORTS_DIR", str(tmp_path / "reports"))
    _a_run_that_ran_a_tool(tmp_path)
    named = client.post("/api/v1/courier/report", json=_the_answer(trace_id="someone-elses"), headers=_headers(CELL_TOKEN))
    assert named.status_code == 400 and not (tmp_path / "reports").exists()

    answer = client.post("/api/v1/courier/report", json=_the_answer(), headers=_headers(CELL_TOKEN))
    assert answer.status_code == 200, answer.text
    slug = answer.json()["slug"]
    assert slug and reports.read(slug).trace_id == "t-1"


def test_the_courier_files_one_report_a_run_and_answers_a_second_call_with_the_one_that_stands(client, tmp_path, monkeypatch):
    """A run's answer is filed once, when it ends. A second call under the same capability, whatever it says, writes nothing and is answered with the slug that stands, so the run keeps its link."""
    _stub_live_capability(monkeypatch)
    monkeypatch.setenv("OPENASSIST_REPORTS_DIR", str(tmp_path / "reports"))
    _a_run_that_ran_a_tool(tmp_path)
    first = client.post("/api/v1/courier/report", json=_the_answer(), headers=_headers(CELL_TOKEN))
    assert first.status_code == 200 and first.json()["slug"]
    reports_there = {p.name: p.read_bytes() for p in (tmp_path / "reports").iterdir()}
    for again in (_the_answer(), _the_answer(question="another question", output="# Other\n\n" + "More words. " * 200), _the_answer(output="Short.")):
        answered = client.post("/api/v1/courier/report", json=again, headers=_headers(CELL_TOKEN))
        assert answered.status_code == 200 and answered.json() == first.json(), answered.text
    assert {p.name: p.read_bytes() for p in (tmp_path / "reports").iterdir()} == reports_there


def test_the_courier_files_no_report_for_a_message_or_a_run_that_did_nothing(client, tmp_path, monkeypatch):
    _stub_live_capability(monkeypatch)
    monkeypatch.setenv("OPENASSIST_REPORTS_DIR", str(tmp_path / "reports"))
    nothing_ran = client.post("/api/v1/courier/report", json=_the_answer(), headers=_headers(CELL_TOKEN))
    assert nothing_ran.status_code == 200 and nothing_ran.json() == {"slug": ""}
    _a_run_that_ran_a_tool(tmp_path)
    for says in (_the_answer(output="Short."), _the_answer(status="error"), _the_answer(interactive=False)):
        assert client.post("/api/v1/courier/report", json=says, headers=_headers(CELL_TOKEN)).json() == {"slug": ""}
    assert not (tmp_path / "reports").exists()


def test_the_courier_refuses_a_report_it_cannot_read_or_that_is_too_long(client, tmp_path, monkeypatch):
    from core.api.v1 import roomdoor

    _stub_live_capability(monkeypatch)
    monkeypatch.setenv("OPENASSIST_REPORTS_DIR", str(tmp_path / "reports"))
    _a_run_that_ran_a_tool(tmp_path)
    for bad in (_the_answer(output=7), _the_answer(interactive="yes"), _the_answer(model=None)):
        assert client.post("/api/v1/courier/report", json=bad, headers=_headers(CELL_TOKEN)).status_code == 422
    long = _the_answer(output="x" * (roomdoor.MAX_REPORT_CHARS + 1))
    assert client.post("/api/v1/courier/report", json=long, headers=_headers(CELL_TOKEN)).status_code == 413
    assert not (tmp_path / "reports").exists()


def test_the_report_route_takes_a_capability_and_no_other_bearer(client):
    assert client.post("/api/v1/courier/report", json={}).status_code == 401
    assert client.post("/api/v1/courier/report", json={}, headers=_headers(API_BEARER)).status_code == 401


def test_the_room_asks_the_door_to_file_its_report_and_writes_none_itself(tmp_path, monkeypatch):
    """In the room the reports volume is not mounted. The role is what sends the filing to the door, and nothing is written here."""
    from core.clients import web as web_client
    from core.agent.loop import run as run_mod

    asked: list[dict] = []
    monkeypatch.setattr(web_client, "file_report", lambda fields, **_kw: asked.append(fields) or {"slug": "2026-11-12-found"})
    monkeypatch.setattr(runtime, "_role", "agent")
    monkeypatch.setenv("OPENASSIST_REPORTS_DIR", str(tmp_path / "reports"))
    slug = run_mod._file_report(None, trace_id="t-1", question="q", output="o", status="ok", interactive=True, ns="work", model="m")
    assert slug == "2026-11-12-found" and not (tmp_path / "reports").exists()
    assert asked == [{"question": "q", "output": "o", "status": "ok", "interactive": True, "ns": "work", "model": "m"}], "the run is the capability's, never the body's"


def test_a_host_files_its_own_report(tmp_path, monkeypatch, db):
    from core.agent.loop import run as run_mod

    monkeypatch.setattr(runtime, "_role", None)
    monkeypatch.setenv("OPENASSIST_REPORTS_DIR", str(tmp_path / "reports"))
    assert run_mod._file_report(db, trace_id="t-9", question="q", output="short", status="ok", interactive=True, ns="work", model="m") == ""


def test_a_second_ingest_is_refused_while_one_is_running(client, monkeypatch):
    """The fold is incremental against a cursor that counts lines read, so two of them racing consume each other's lines."""
    _stub_live_capability(monkeypatch)
    audit_mod.INGEST_LOCK.acquire()
    try:
        answer = client.post("/api/v1/courier/ingest", json={},
                             headers=_headers(CELL_TOKEN))
    finally:
        audit_mod.INGEST_LOCK.release()

    assert answer.status_code == 429, answer.text
    assert "keep" in answer.text


def test_the_room_calls_the_courier_instead_of_reading_a_ledger_it_cannot_see(
        db, monkeypatch):
    """In the room `/audit` is not mounted, so globbing it finds nothing and reports success — a held call with no card and a green turn."""
    from core.agent.loop import executors
    from core.clients import web as web_client

    called: list[int] = []
    monkeypatch.setattr(web_client, "courier_ingest", lambda **_kw: called.append(1) or {})
    monkeypatch.setattr(runtime, "_role", "agent")
    monkeypatch.setattr("core.security.critic.review_quietly", lambda *a, **k: None)

    assert executors.ingest_quietly(db, "t-1") is None
    assert called == [1], "the room folded a ledger it cannot read"


def test_a_courier_that_does_not_land_makes_the_turn_say_so(db, monkeypatch):
    """Never `ok`, and never a pause with no card."""
    from core.agent.loop import executors
    from core.clients import web as web_client

    def unreachable(**_kw):
        raise web_client.WebUnavailable("the door is not answering")

    monkeypatch.setattr(web_client, "courier_ingest", unreachable)
    monkeypatch.setattr(runtime, "_role", "agent")

    said = executors.ingest_quietly(db, "t-1")
    assert said, "the room swallowed a fold it could not do"
    assert "could not check whether the guard held anything" in said
    assert "asking again" in said
    # NO EXCEPTION CLASS NAME: the person cannot act on one, and this sentence is read
    # by a person rather than by whoever is debugging the courier.
    assert "WebUnavailable" not in said


def test_a_host_still_treats_the_fold_as_bookkeeping(db, monkeypatch):
    """On a host this process is the one that can read the ledger, and a failure here must never fail a finished run — the rule that has always held."""
    monkeypatch.setattr(runtime, "_role", None)
    monkeypatch.setattr("core.security.audit.ingest",
                        lambda _conn: (_ for _ in ()).throw(OSError("disk")))
    monkeypatch.setattr("core.security.critic.review_quietly", lambda *a, **k: None)

    from core.agent.loop import executors as ex

    assert ex.ingest_quietly(db, "t-1") is None, (
        "a host turned a bookkeeping failure into a failed run")


def test_folding_one_held_line_twice_leaves_one_card(tmp_path, monkeypatch):
    """The door and the room both fold this ledger now, and the fold is what has to be idempotent — not a statement copied into a test."""
    import json

    from core.db.events import SqliteEventSink
    from core.security.audit import ingest
    from core.types import Caps, Event, now_ms

    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    (tmp_path / "audit").mkdir()
    conn = fresh_db(tmp_path / "j.db")
    sink = SqliteEventSink(conn)
    sink.start_run("t1", "do a thing", "work", "cheap", "local", Caps(), now_ms())
    sink.emit(Event(trace_id="t1", span_id="toolu_c", parent_id="turn-1",
                    kind="tool_call", tool="Write", ns="work", allowed=None))

    held = {"ts_ms": now_ms(), "trace_id": "t1", "span_id": "toolu_c", "ns": "work",
            "tool": "Write", "decision": "need_approval",
            "rule": "irreversible-needs-approval", "reason": "it writes"}
    with (tmp_path / "audit" / "gateway-20260920.jsonl").open("a") as handle:
        handle.write(json.dumps(held) + "\n")

    first = ingest(conn)
    assert len(first.get("new_approvals", [])) == 1

    # The cursor has moved, so a second fold sees nothing — but a REPLAYED line must not
    # produce a second card either, which is what the courier's retry would send.
    with (tmp_path / "audit" / "gateway-20260920.jsonl").open("a") as handle:
        handle.write(json.dumps(held) + "\n")
    second = ingest(conn)

    assert second.get("new_approvals", []) == [], (
        "a replayed held line filed a second card for one held call")
    assert conn.execute("SELECT COUNT(*) FROM approvals WHERE span_id = 'toolu_c'"
                        ).fetchone()[0] == 1
    conn.close()


def test_a_turn_whose_held_calls_were_never_filed_does_not_report_ok(db, monkeypatch):
    import asyncio
    import types

    from core.agent.loop import executors
    from core.types import Event

    class _Adapter:
        last_status, last_output = "ok", "here is your answer"

        def __init__(self, *a, **kw):
            pass

        async def run_task(self, *_a, **_kw):
            yield Event(trace_id="t-1", span_id="s", kind="answer", status="ok")

    monkeypatch.setattr("core.agent.turn.AgentLoop", _Adapter)
    monkeypatch.setattr("core.agent.loop.replay.make_checkpointer", lambda _c: None)
    monkeypatch.setattr(executors, "ingest_quietly",
                        lambda *_a, **_k: "this turn could not check whether the guard "
                                          "held anything for you to approve")

    route = types.SimpleNamespace(model="m", caps=None)
    ctx = types.SimpleNamespace(trace_id="t-1")
    sink = types.SimpleNamespace(emit=lambda _e: None)

    status, output, _events = asyncio.run(executors._owned_loop(
        "a task", route, ctx, sink, conn=db, client=object()))

    assert status == "error", "the turn reported the adapter's own status while its held calls were never filed"
    assert "could not check whether the guard held anything" in output
    assert "the engine reported" not in output, "the courier's own sentence was labelled as the engine's."


@pytest.mark.parametrize("status, failed", [
    # 429: an ingest is in flight and the lines keep, which the cursor makes safe.
    pytest.param(429, False, id="already-folding"),
    # Any other refusal is the fold never happening: the room cannot tell whether something was held.
    pytest.param(401, True, id="refused"),
])
def test_only_a_door_already_folding_is_not_a_failed_turn(db, monkeypatch, status, failed):
    from core.agent.loop import executors
    from core.clients import web as web_client

    def refused(**_kw):
        raise web_client.WebRefused("no", status=status)

    monkeypatch.setattr(web_client, "courier_ingest", refused)
    monkeypatch.setattr(runtime, "_role", "agent")

    assert bool(executors.ingest_quietly(db, "t-1")) is failed


def test_the_client_calls_the_route_the_door_actually_serves(monkeypatch, tmp_path):
    """The client had no execution at all: its URL, its bearer header and its body were unverified, so a typo in the path would have shipped green past every test above — they all monkeypatch the client away."""
    import json
    import threading
    from http.server import BaseHTTPRequestHandler, HTTPServer

    from core.api import create_app
    from core.clients import web as web_client
    from core.security import capability as capability_mod

    served = {p for p in create_app(tmp_path / "x.db").openapi()["paths"]
              if "courier" in p}
    assert served, "the door serves no courier route"

    seen: dict = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):                                    # noqa: N802
            seen["path"] = self.path
            seen["bearer"] = self.headers.get("Authorization")
            seen["body"] = self.rfile.read(int(self.headers.get("Content-Length") or 0))
            payload = json.dumps({"approvals": 1, "new_approvals": [7]}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)

        def log_message(self, *_a):                           # noqa: A003
            return

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        monkeypatch.setenv("OPENASSIST_WEB_URL",
                           f"http://127.0.0.1:{server.server_address[1]}")
        # /api/v1/courier/ingest takes a live turn capability only, with no env fallback.
        with capability_mod.use(CELL_TOKEN):
            answer = web_client.courier_ingest()
    finally:
        server.shutdown()

    assert answer == {"approvals": 1, "new_approvals": [7]}
    assert seen["path"] in served, (
        f"the room posts to {seen['path']}, and the door serves {sorted(served)}")
    assert seen["bearer"] == f"Bearer {CELL_TOKEN}", (
        "the room sent the wrong bearer, or none")


def test_a_door_that_is_not_there_is_unavailable_not_refused(monkeypatch):
    """The two arms mean different things to the caller: one keeps the lines, the other does not."""
    from core.clients import web as web_client
    from core.security import capability as capability_mod

    monkeypatch.setenv("OPENASSIST_WEB_URL", "http://127.0.0.1:1")

    with capability_mod.use(CELL_TOKEN), pytest.raises(web_client.WebUnavailable):
        web_client.courier_ingest(timeout=2.0)


def test_courier_ingest_refuses_locally_with_no_capability_in_flight(monkeypatch):
    """The dead `OPENASSIST_CELL_TOKEN` fallback is gone: with no capability in flight, `courier_ingest` refuses before a request ever leaves this process, the same shape `core/clients/hostd.py`'s `_require_bearer` refuses with — never a `Bearer ` sent empty for the console to answer with a generic, harder-to-read 401."""
    from core.clients import web as web_client

    monkeypatch.setenv("OPENASSIST_WEB_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("OPENASSIST_CELL_TOKEN", CELL_TOKEN)  # set, and still not read

    with pytest.raises(web_client.WebRefused, match="no turn capability"):
        web_client.courier_ingest(timeout=2.0)


def test_two_threads_folding_one_replayed_line_file_one_card(tmp_path):
    """The concurrency the lock exists for, driven rather than reasoned about."""
    import json
    import threading

    from core.db import migrate as migrations
    from core.db.events import SqliteEventSink
    from core.security.audit import ingest
    from core.types import Caps, Event, now_ms

    audit_dir = tmp_path / "audit"
    audit_dir.mkdir()
    os.environ["OPENASSIST_AUDIT_DIR"] = str(audit_dir)
    try:
        setup = fresh_db(tmp_path / "j.db")
        sink = SqliteEventSink(setup)
        sink.start_run("t1", "a thing", "work", "cheap", "local", Caps(), now_ms())
        sink.emit(Event(trace_id="t1", span_id="toolu_c", parent_id="turn-1",
                        kind="tool_call", tool="Write", ns="work", allowed=None))
        held = {"ts_ms": now_ms(), "trace_id": "t1", "span_id": "toolu_c", "ns": "work",
                "tool": "Write", "decision": "need_approval",
                "rule": "irreversible-needs-approval", "reason": "it writes"}
        with (audit_dir / "gateway-20260920.jsonl").open("a") as handle:
            for _ in range(2):                    # the same line, twice: a replay
                handle.write(json.dumps(held) + "\n")
        setup.close()

        filed: list = []

        def fold():
            conn = migrations.connect(tmp_path / "j.db")
            try:
                filed.append(ingest(conn).get("new_approvals", []))
            finally:
                conn.close()

        threads = [threading.Thread(target=fold) for _ in range(2)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=30)

        check = migrations.connect(tmp_path / "j.db")
        try:
            cards = check.execute(
                "SELECT COUNT(*) FROM approvals WHERE span_id = 'toolu_c'").fetchone()[0]
        finally:
            check.close()
    finally:
        os.environ.pop("OPENASSIST_AUDIT_DIR", None)

    assert cards == 1, f"two folds filed {cards} cards for one held call"
    assert sum(len(ids) for ids in filed) == 1, (
        f"two folds both claimed to have filed a card: {filed}")


def test_a_fold_holds_the_lock_for_its_whole_pass(tmp_path, monkeypatch):
    """The lock guards the cursor, not the card."""
    import threading

    from core.security import audit as audit_module

    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    (tmp_path / "audit").mkdir()
    conn = fresh_db(tmp_path / "j.db")
    # A LINE TO FOLD, or the pass returns before it reaches the cursor at all — the same
    # empty-directory hole that hid the read-only connection.
    _a_held_call(conn, tmp_path / "audit")

    free_while_folding: list[bool] = []
    real = audit_module._advance

    def watched(*args, **kwargs):
        def probe():
            got = audit_module.INGEST_LOCK.acquire(blocking=False)
            free_while_folding.append(got)
            if got:
                audit_module.INGEST_LOCK.release()

        other = threading.Thread(target=probe)
        other.start()
        other.join(timeout=10)
        return real(*args, **kwargs)

    monkeypatch.setattr(audit_module, "_advance", watched)
    try:
        audit_module.ingest(conn)
    finally:
        conn.close()

    assert free_while_folding, "the fold never reached the point this watches"
    assert not any(free_while_folding), "another thread took the ingest lock while a fold was mid-pass"


# Toy routers, no OpenAssist imports: a route-level `Depends` cannot loosen a router-level one,
# which is the claim `courier` in `core/api/v1/_base.py` rests on.

def test_a_route_dependency_cannot_loosen_a_router_dependency():
    """The trap, on toy routers, so it fails the day somebody 'simplifies' the fourth router away."""
    from fastapi import APIRouter, Depends, FastAPI, HTTPException
    from fastapi.testclient import TestClient

    def strict():
        raise HTTPException(status_code=401, detail="the router says no")

    def loose():
        return None

    router = APIRouter(dependencies=[Depends(strict)])

    @router.get("/hopeful", dependencies=[Depends(loose)])
    def hopeful():
        return {"reached": True}

    app = FastAPI()
    app.include_router(router)

    assert TestClient(app).get("/hopeful").status_code == 401
