"""`GET /api/v1/overview/live`: the Overview's one read, through the real app."""

from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db.events import SqliteEventSink
from core.agent.loop import runbus
from core.settings.budget import start_of_today_ms
from core.types import Caps, Event
from tests.doubles import fresh_db

LIVE = "/api/v1/overview/live"


@pytest.fixture
def api(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    db = tmp_path / "openassist.db"
    conn = fresh_db(db)
    runbus._reset_for_tests()
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    client.conn, client.audit = conn, tmp_path / "audit"
    yield client
    conn.close()


def _span(conn, trace, span, **kw):
    now = int(time.time() * 1000)
    sink = SqliteEventSink(conn)
    if not conn.execute("SELECT 1 FROM runs WHERE trace_id = ?", (trace,)).fetchone():
        sink.start_run(trace, "hello", "work", "cheap", "provider:custom", Caps(), now - 5000, model="m", raw_prompt="hello")
    sink.emit(Event(trace_id=trace, span_id=span, kind=kw.pop("kind", "tool_call"), ts=kw.pop("ts", now - 1000), **kw))


@pytest.mark.anonymous
def test_the_route_wants_the_bearer(api):
    assert TestClient(api.app).get(LIVE).status_code == 401


def test_an_empty_machine_answers_the_empty_shape_not_an_error(api):
    got = api.get(LIVE)
    assert got.status_code == 200
    body = got.json()
    assert body["spans"] == [] and body["runs"] == [] and body["cursor"] == 0 and body["facts"]["runs"] == 0


def test_a_span_joins_the_gateways_audit_line_by_its_id_and_the_cursor_answers_the_next_read(api):
    _span(api.conn, "t1", "c1", tool="web_fetch")
    api.audit.mkdir()
    (api.audit / "gateway-20991231.jsonl").write_text(json.dumps(
        {"trace_id": "t1", "span_id": "c1", "decision": "allow", "rule": "web-fetch", "host": "example.org", "ts_ms": int(time.time() * 1000)}) + "\n")

    body = api.get(LIVE).json()

    (span,) = body["spans"]
    assert (span["host"], span["rule"], span["origin"], span["verdict"]) == ("example.org", "web-fetch", "edge", "allowed")
    assert [h["host"] for h in body["hosts"]] == ["example.org"] and body["facts"]["hosts"] == 1
    _span(api.conn, "t1", "c2", tool="bash")
    assert [s["span_id"] for s in api.get(LIVE, params={"since": body["cursor"]}).json()["spans"]] == ["c2"]
    assert [s["span_id"] for s in api.get(LIVE, params={"trace": "t1"}).json()["spans"]] == ["c1", "c2"]


def test_a_broker_that_cannot_be_asked_is_said_and_the_map_still_reads(api):
    # `tests/api/conftest.py` points the broker at a closed port.
    body = api.get(LIVE).json()
    assert body["rooms_read"] is False


def test_no_broker_named_means_no_room_runs_not_a_failed_read(api, monkeypatch):
    monkeypatch.delenv("OPENASSIST_ROOMS_URL")
    assert api.get(LIVE).json()["rooms_read"] is True


def test_a_pending_card_and_a_run_going_are_in_the_answer(api):
    _span(api.conn, "t1", "c1", tool="bash", status="needs_approval")
    api.conn.execute("UPDATE runs SET status = 'running' WHERE trace_id = 't1'")
    api.conn.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) VALUES ('t1', 'c1', 'work', 'bash', 'ask', 'r', ?)",
                     (int(time.time() * 1000),))
    api.conn.commit()
    runbus.register("t1")
    runbus.publish("t1", "routed", {"model": "m"})

    body = api.get(LIVE).json()

    assert [c["span_id"] for c in body["needs"]] == ["c1"]
    assert body["flying"] == [{"trace_id": "t1", "last": "routed", "model": "m", "tool": None, "plugin": None, "tool_span": None, "tool_ts": None}]
    assert [s["verdict"] for s in body["spans"]] == ["held"]


def test_a_run_in_a_tool_says_which_until_the_tools_own_row_lands(api):
    _span(api.conn, "t1", "c0", tool="bash")
    api.conn.execute("UPDATE runs SET status = 'running' WHERE trace_id = 't1'")
    api.conn.commit()
    runbus.register("t1")
    runbus.publish("t1", "tool_started", runbus.tool_started_frame("t1", "c1", "mcp__gmail__search_messages"))

    (busy,) = api.get(LIVE).json()["flying"]
    assert (busy["trace_id"], busy["tool"], busy["plugin"], busy["tool_span"]) == ("t1", "mcp__gmail__search_messages", "gmail", "c1")

    runbus.publish("t1", "span", {"kind": "tool_call", "span_id": "c1", "trace_id": "t1"})
    assert api.get(LIVE).json()["flying"][0]["tool"] is None


def test_the_days_spend_is_read_from_the_consoles_own_ledger_beside_the_setting_it_holds_as_a_hint(api):
    _span(api.conn, "t1", "m1", kind="model_call", provider="anthropic", model="m", cost=1.25, ts=start_of_today_ms())
    spend = api.get(LIVE).json()["spend"]
    assert (spend["spent"], spend["hint_ceiling"]) == (1.25, 5.0), "the console's own setting, default 5 USD a day: hostd enforces its own, which this does not read"
    assert "ceiling" not in spend


def test_a_spend_deny_or_a_zero_cap_reads_as_a_hint_of_nothing_not_the_setting(api, monkeypatch):
    from core.security import gateway_client
    from core.settings import store as settings_mod

    monkeypatch.setattr(gateway_client, "reload", lambda timeout_s=5.0: "")
    settings_mod.set_value(api.conn, "ask.spend", "deny")
    assert api.get(LIVE).json()["spend"]["hint_ceiling"] == 0.0
    settings_mod.set_value(api.conn, "ask.spend", "allow")
    settings_mod.set_value(api.conn, "caps.metered_budget_usd_per_day", 0)
    api.conn.commit()
    assert api.get(LIVE).json()["spend"]["hint_ceiling"] == 0.0


def _room_window(span, trace="t1"):
    row = {"room": "r1", "conn": "c1", "kind": "conn", "host": "gmail.googleapis.com:443", "allowed": True, "reason": "host matched allowed domain in rule", "opened_ms": 1, "closed_ms": 2,
           "bytes_in": 900, "bytes_out": 80, "error": "", "outlived_call": False, "between_calls": False,
           "call": {"trace": trace, "span": span, "tool": "search_gmail_messages", "started_ms": 0, "ended_ms": 3}}
    return {"rooms": [{"room": "r1", "plugin": "google-workspace", "unreadable": 0, "gap": False}], "rows": [row], "truncated": False}


def test_what_crossed_a_rooms_smokescreen_is_read_from_midnight_and_joined_to_the_call_that_made_it(api, monkeypatch):
    from core.sandbox.rooms import RoomsBroker

    _span(api.conn, "t1", "c1", tool="mcp__google-workspace__search_gmail_messages", allowed=1, status="ok", latency_ms=10)
    asked: list = []
    monkeypatch.setattr(RoomsBroker, "egress", lambda self, trace=None, *, since_ms=None: asked.append((trace, since_ms)) or _room_window("c1"))

    body = api.get(LIVE).json()

    assert asked == [(None, start_of_today_ms())] and body["egress_read"] is True
    (crossed,) = body["spans"][0]["crossed"]
    assert (crossed["host"], crossed["bytes_in"], crossed["bytes_out"], crossed["allowed"]) == ("gmail.googleapis.com", 900, 80, True)


def test_the_days_windows_are_asked_once_in_their_time_however_often_the_page_refetches(api, monkeypatch):
    from core.clients import hostd as hostd_client
    from core.sandbox.rooms import RoomsBroker

    asked: list = []
    monkeypatch.setattr(RoomsBroker, "egress", lambda self, trace=None, *, since_ms=None: asked.append("egress") or _room_window("x"))
    monkeypatch.setattr(hostd_client, "forwards", lambda trace=None, **kw: asked.append("forwards") or {"forwards": [], "truncated": False})
    for _ in range(3):
        assert api.get(LIVE).status_code == 200
    assert asked == ["egress", "forwards"]


def test_a_broker_or_hostd_that_cannot_be_asked_is_said_and_the_page_still_answers(api, monkeypatch):
    from core.clients import hostd as hostd_client
    from core.sandbox.rooms import RoomsBroker, RoomsError

    def down(*_a, **_k):
        raise RoomsError(502, "engine", "the broker is down")

    monkeypatch.setattr(RoomsBroker, "egress", down)
    monkeypatch.setattr(hostd_client, "forwards", lambda *a, **k: (_ for _ in ()).throw(hostd_client.HostdUnavailable("hostd is not reachable")))
    got = api.get(LIVE)
    assert got.status_code == 200
    body = got.json()
    assert (body["egress_read"], body["forwards_read"], body["rooms_read"]) == (False, False, False)


def test_no_broker_named_is_no_room_crossed_anything_not_a_failed_read(api, monkeypatch):
    monkeypatch.delenv("OPENASSIST_ROOMS_URL")
    body = api.get(LIVE).json()
    assert body["egress_read"] is True and body["unwitnessed"] == [] and body["between_calls"] == []


def test_a_forward_hostd_recorded_for_the_model_call_proves_its_key_on_the_span(api, monkeypatch):
    from core.clients import hostd as hostd_client

    _span(api.conn, "t1", "m" * 32, kind="model_call", provider="anthropic", model="m")
    seen: list = []
    forward = {"fwd": "f", "ts_ms": 1, "trace": "t1", "span": "m" * 32, "slug": "anthropic", "path": "v1/messages", "reservation": 1, "gate": 200, "status": "200", "head_ms": 4, "end_ms": 9}
    monkeypatch.setattr(hostd_client, "forwards", lambda trace=None, **kw: seen.append((trace, kw)) or {"forwards": [forward], "truncated": False})
    body = api.get(LIVE).json()
    assert body["forwards_read"] is True and body["spans"][0]["key"] == {"gate": 200, "status": "200", "head_ms": 4, "end_ms": 9}
    assert seen[0][0] is None and seen[0][1]["since_ms"] == start_of_today_ms()


def test_the_clocks_next_run_is_in_the_answer_and_a_schedule_that_cannot_be_read_leaves_it_out(api, monkeypatch):
    from core.views.reads import schedule

    monkeypatch.setattr(schedule, "next_job", lambda conn, now: {"title": "Nightly curate", "at": now + 1000})
    assert api.get(LIVE).json()["next_job"]["title"] == "Nightly curate"

    def broken(conn, now):
        raise ValueError("the schedule file is torn")

    monkeypatch.setattr(schedule, "next_job", broken)
    assert api.get(LIVE).json()["next_job"] is None


def test_a_line_older_than_the_hour_still_counts_toward_the_days_hosts_and_reach_and_a_silent_calls_verdict(api):
    """The route keeps the day's lines slim past the hour (`overview_sources.Slim`): what the day reads of them is unchanged, the hour's spans keep their reason."""
    now = int(time.time() * 1000)
    old = now - 2 * 3_600_000                                      # past the hour, inside the rolling day
    _span(api.conn, "t1", "gone", tool="web_fetch", ts=old, allowed=None, status="ok")
    _span(api.conn, "t1", "recent", tool="web_fetch", allowed=1, status="ok")
    api.audit.mkdir()
    lines = [{"trace_id": "t1", "span_id": "gone", "decision": "deny", "rule": "egress-not-allowlisted", "host": "old.example", "ts_ms": old, "tool": "web_fetch", "reason": "not on the list"},
             {"trace_id": "t1", "span_id": "kept", "decision": "executed", "rule": "broker-fetched", "host": "fetched.example", "ts_ms": old, "tool": "web_fetch"},
             {"trace_id": "t1", "span_id": "kept", "decision": "allow", "rule": "web-fetch", "host": "fetched.example", "ts_ms": old, "tool": "web_fetch"},
             {"trace_id": "t1", "span_id": "recent", "decision": "allow", "rule": "web-fetch", "host": "now.example", "ts_ms": now - 1000, "reason": "inside", "ticket": True}]
    (api.audit / "gateway-20991231.jsonl").write_text("".join(json.dumps(line) + "\n" for line in lines))

    body = api.get(LIVE).json()

    assert sorted(h["host"] for h in body["hosts"]) == ["fetched.example", "now.example"]
    assert body["facts"]["denied"] == 1, "a call nobody policed that the gateway refused an hour ago is still the day's refusal"
    if old >= start_of_today_ms():                                 # what the day reached is today's, from local midnight
        assert any(row["host"] == "fetched.example" and row["via"] == "edge" for row in body["facts"]["reached"])
    (recent,) = [span for span in body["spans"] if span["span_id"] == "recent"]
    assert (recent["reason"], recent["ticket"], recent["host"]) == ("inside", True, "now.example")


def test_the_sources_are_built_with_the_app_not_on_the_first_request(api):
    assert api.app.state.overview_sources is not None


def test_a_cursor_and_a_trace_are_two_questions_and_asking_both_is_refused(api):
    got = api.get(LIVE, params={"since": 1, "trace": "t1"})
    assert got.status_code == 422 and got.json()["error"] == "since_with_trace"


def test_the_audit_files_and_the_plugin_specs_are_kept_between_reads(api):
    api.audit.mkdir()
    (api.audit / "gateway-20991231.jsonl").write_text(json.dumps({"span_id": "c1", "decision": "allow", "host": "a.example", "ts_ms": int(time.time() * 1000)}) + "\n")
    api.get(LIVE)
    held = api.app.state.overview_sources
    api.get(LIVE)
    assert api.app.state.overview_sources is held
    assert [h["host"] for h in api.get(LIVE).json()["hosts"]] == ["a.example"]


@pytest.mark.parametrize("query", ["since=-1", "since=soon", "trace="])
def test_a_malformed_query_is_a_422(api, query):
    assert api.get(f"{LIVE}?{query}").status_code == 422
