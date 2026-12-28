"""The run outlives the request that asked for it."""

from __future__ import annotations

import asyncio
import contextlib
import sqlite3
import threading
import time

import pytest
from fastapi.testclient import TestClient

from core import runtime
from core.agent.loop import runbus
from core.api import create_app
from core.db import migrate as migrations
from tests.doubles import fresh_db, wait_until

TOKEN = "runbus-token"


@pytest.fixture
def wired(tmp_path, monkeypatch):
    from tests.doubles import ReplayClient, use_scripted_model

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)

    def scripted(*_args, **_kwargs):
        return ReplayClient([{"text": "forty two", "tokens_in": 11, "tokens_out": 3}] * 8)

    use_scripted_model(monkeypatch, scripted)

    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    runbus._reset_for_tests()
    client = TestClient(create_app(db_path))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, conn
    conn.close()


def _settle(conn, session_id: str, *, timeout_s: float = 20.0):
    """Wait for the detached worker to write the assistant turn."""
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        row = conn.execute(
            "SELECT content, trace_id, status FROM messages WHERE session_id = ? "
            "AND role = 'assistant' ORDER BY id DESC LIMIT 1", (session_id,)).fetchone()
        if row is not None:
            return dict(row)
        time.sleep(0.05)
    return None


def test_the_answer_survives_a_client_that_hangs_up_mid_turn(wired):
    """The defect, stated as a test: read ONE frame, drop the connection."""
    client, conn = wired
    session = client.post("/api/v1/sessions", json={"title": "detach"}).json()

    with client.stream("POST", f"/api/v1/sessions/{session['id']}/chat",
                       json={"content": "what is six times seven",
                             "model": "openassist-auto"}) as response:
        assert response.status_code == 200
        first = next(response.iter_lines())
        assert "accepted" in first, 'the run must be named before it starts'

    landed = _settle(conn, session["id"])
    assert landed is not None, 'the assistant turn was never written. The client hung up and took the run with it'
    assert landed["trace_id"], "the answer landed with no run behind it"

    run = conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                       (landed["trace_id"],)).fetchone()
    assert run["status"] != "running", f"the run row still says {run['status']!r} after the answer was written"


def test_the_transcript_is_written_by_the_worker_not_the_watcher(wired, monkeypatch):
    """Bookkeeping moved onto the run's own thread and connection."""
    client, conn = wired
    monkeypatch.setattr(runtime, "_role", "console")
    session = client.post("/api/v1/sessions", json={"title": "ownership"}).json()
    with client.stream("POST", f"/api/v1/sessions/{session['id']}/chat",
                       json={"content": "hello", "model": "openassist-auto"}) as response:
        next(response.iter_lines())

    landed = _settle(conn, session["id"])
    assert landed is not None
    op = conn.execute(
        "SELECT kind, status, pid, writer, ended_ms, trace_id FROM operations "
        "WHERE trace_id = ?", (landed["trace_id"],)).fetchone()
    assert op is not None, 'no operations row for the run'
    assert op["ended_ms"], "the operation was never closed"
    assert op["pid"], "an operations row with no pid cannot be swept by reap_orphans"
    # The turn's row is the ONE row `reap_orphans` ever judges, so the stamp that tells the door's turns from
    # the room's has to be on this one and not only on `progress.operation`'s.
    assert op["writer"] == "console"


def test_a_second_watcher_can_subscribe_to_a_run_it_did_not_start(wired):
    """`GET /runs/{trace_id}/stream` — the missing half of a run that outlives its tab."""
    client, conn = wired
    session = client.post("/api/v1/sessions", json={"title": "rejoin"}).json()
    with client.stream("POST", f"/api/v1/sessions/{session['id']}/chat",
                       json={"content": "hello again", "model": "openassist-auto"}) as response:
        next(response.iter_lines())

    landed = _settle(conn, session["id"])
    trace_id = landed["trace_id"]

    with client.stream("GET", f"/api/v1/runs/{trace_id}/stream") as second:
        assert second.status_code == 200
        body = "".join(second.iter_text())
    assert "event: done" in body, 'a run that has already finished must answer immediately'
    assert trace_id in body


def test_streaming_an_unknown_run_is_a_404_not_an_empty_stream(wired):
    client, _conn = wired
    assert client.get("/api/v1/runs/nope-not-a-run/stream").status_code == 404


def test_a_run_declared_and_not_yet_begun_is_followed_not_refused(wired):
    """A Stop with a message waiting hands over to a run `done` already names (`continues`)."""
    client, _conn = wired
    runbus.register("t-next")
    got: dict = {}
    reader = threading.Thread(target=lambda: got.update(response=client.get("/api/v1/runs/t-next/stream")), daemon=True)
    reader.start()
    deadline = time.monotonic() + 10
    while reader.is_alive() and not runbus._TOPICS["t-next"].subs and time.monotonic() < deadline:
        time.sleep(0.005)                                           # on the live feed before the run's first frame is published
    runbus.publish("t-next", "done", {"trace_id": "t-next", "status": "ok", "output": "Blue."})
    reader.join(timeout=10)

    response = got["response"]
    assert response.status_code == 200, response.text
    assert "event: accepted" in response.text and "event: done" in response.text and "Blue." in response.text


def test_late_subscribers_get_the_frames_they_missed():
    """The replay ring, at the unit level: a subscriber that arrives after the fact is told everything, in order."""
    runbus._reset_for_tests()
    runbus.publish("t1", "accepted", {"trace_id": "t1"})
    runbus.publish("t1", "span", {"n": 1})

    async def drive():
        seen = []
        agen = runbus.follow("t1")

        async def reader():
            async for frame in agen:
                seen.append(frame)

        task = asyncio.create_task(reader())
        await wait_until(lambda: runbus._TOPICS["t1"].subs)        # on the live feed before the next frame is published
        runbus.publish("t1", "span", {"n": 2})
        runbus.publish("t1", "done", {"status": "ok"})
        await asyncio.wait_for(task, timeout=2)
        return seen

    seen = asyncio.run(drive())
    assert [name for name, _ in seen] == ["accepted", "span", "span", "done"]
    assert [p.get("n") for name, p in seen if name == "span"] == [1, 2], (
        "the ring and the live feed disagreed about order — a frame published during the "
        "handover fell down the gap between them")


def test_the_ring_keeps_the_first_frame_when_it_overflows():
    """A deep fan-out can emit more spans than the ring holds."""
    runbus._reset_for_tests()
    runbus.publish("t2", "routed", {"model": "opus"})
    for i in range(runbus._RING + 50):
        runbus.publish("t2", "span", {"n": i})

    frames = runbus.backlog_of("t2")
    assert len(frames) <= runbus._RING
    assert frames[0] == ("routed", {"model": "opus"})
    assert frames[-1][1]["n"] == runbus._RING + 49, "the newest span was dropped, not the oldest"


def test_a_dead_subscriber_cannot_fail_a_run():
    """A browser tab that closed while a frame was in flight must not raise into the worker thread."""
    runbus._reset_for_tests()

    class DeadLoop:
        def call_soon_threadsafe(self, *_args):
            raise RuntimeError("Event loop is closed")

    with runbus._LOCK:
        runbus._topic("t3").subs.append((DeadLoop(), asyncio.Queue()))
    runbus.publish("t3", "span", {"n": 1})          # must not raise
    assert runbus.backlog_of("t3") == [("span", {"n": 1})]


def test_a_killed_process_closes_its_runs_on_evidence_not_on_a_timer(tmp_path):
    """`reap_orphans`: a pid that no longer exists is proof, and proof beats a thirty-minute wall-clock cap."""
    from core.agent.loop import reap as activity_mod
    from core.types import now_ms

    conn = fresh_db(tmp_path / "openassist.db")
    started = now_ms()
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
        "cap_max_wall_s) VALUES ('orphan', 'q', 'work', 'cheap', 'x', ?, 'running', 1800)",
        (started,))
    conn.execute(
        "INSERT INTO operations (kind, label, started_ms, status, pid, updated_ms, trace_id) "
        "VALUES ('chat', 'q', ?, 'running', 999999, ?, 'orphan')", (started, started))
    # A run with no operations row is NOT this reaper's business: no evidence, no verdict.
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
        "cap_max_wall_s) VALUES ('quiet', 'q', 'work', 'cheap', 'x', ?, 'running', 1800)",
        (started,))
    conn.commit()

    reaped = activity_mod.reap_orphans(conn)
    assert reaped == ["orphan"]
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 'orphan'"
                        ).fetchone()["status"] == "abandoned"
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 'quiet'"
                        ).fetchone()["status"] == "running", (
        "a run with no pid evidence was closed anyway — that is the same lie in the "
        "other direction")
    conn.close()


def test_a_live_process_is_never_reaped(tmp_path):
    import os

    from core.agent.loop import reap as activity_mod
    from core.types import now_ms

    conn = fresh_db(tmp_path / "openassist.db")
    started = now_ms()
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES ('mine', 'q', 'work', 'cheap', 'x', ?, 'running')", (started,))
    conn.execute(
        "INSERT INTO operations (kind, label, started_ms, status, pid, updated_ms, trace_id) "
        "VALUES ('chat', 'q', ?, 'running', ?, ?, 'mine')", (started, os.getpid(), started))
    conn.commit()
    assert activity_mod.reap_orphans(conn) == []
    conn.close()


def test_denying_any_pause_closes_its_run(tmp_path):
    """The branch that closed a run on denial fired only for cloud-asks."""
    from core.security.approvals import close_denied_run, decide
    from core.types import now_ms

    conn = fresh_db(tmp_path / "openassist.db")
    for trace, rule in (("cloud", "cloud-ask-needs-grant"), ("action", "irreversible")):
        conn.execute(
            "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, output) "
            "VALUES (?, 'q', 'work', 'hard', 'claude', ?, 'needs_approval', 'paused on X')",
            (trace, now_ms()))
        conn.execute(
            "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
            "VALUES (?, 's', 'work', 'Bash', ?, 'because', ?)", (trace, rule, now_ms()))
    conn.commit()

    for approval_id in (1, 2):
        assert decide(conn, approval_id, "denied", by="test:owner")
        assert close_denied_run(conn, approval_id)

    for trace in ("cloud", "action"):
        row = conn.execute("SELECT status, output, ended_ts FROM runs WHERE trace_id = ?",
                           (trace,)).fetchone()
        assert row["status"] == "refused", f'{trace}'
        assert row["ended_ts"], f"{trace}: closed without an end time"
        assert "paused on X" not in (row["output"] or ""), f'{trace}: the run still describes the pause'
    conn.close()


def test_the_two_denials_say_different_things_because_different_things_are_true(tmp_path):
    """A denied cloud ask can be re-asked locally."""
    from core.security.approvals import close_denied_run, decide
    from core.types import now_ms

    conn = fresh_db(tmp_path / "openassist.db")
    for trace, rule in (("cloud", "cloud-ask-no-grant"), ("action", "irreversible")):
        conn.execute(
            "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
            "VALUES (?, 'q', 'work', 'hard', 'claude', ?, 'needs_approval')",
            (trace, now_ms()))
        conn.execute(
            "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
            "VALUES (?, 's', 'work', 'Bash', ?, 'because', ?)", (trace, rule, now_ms()))
    conn.commit()
    for approval_id in (1, 2):
        decide(conn, approval_id, "denied", by="test:owner")
        close_denied_run(conn, approval_id)

    cloud = conn.execute("SELECT output FROM runs WHERE trace_id = 'cloud'").fetchone()[0]
    action = conn.execute("SELECT output FROM runs WHERE trace_id = 'action'").fetchone()[0]
    assert "local model" in cloud
    assert "local model" not in action, 'a denied irreversible action was offered a local re-run'
    assert "never performed" in action
    conn.close()


def test_an_offer_row_has_no_run_to_close(tmp_path):
    """`offer:` approvals are standing-grant asks raised out of band."""
    from core.security.approvals import close_denied_run, decide
    from core.types import now_ms

    conn = fresh_db(tmp_path / "openassist.db")
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES ('offer:curator', 's', 'work', 'cloud', 'cloud-ask-offer', 'x', ?)",
        (now_ms(),))
    conn.commit()
    decide(conn, 1, "denied", by="test:owner")
    assert close_denied_run(conn, 1) is None
    conn.close()


def test_the_id_in_the_accepted_frame_is_answerable_immediately(wired):
    """The `accepted` frame hands out a trace id before anything has been decided."""
    import json as json_mod

    client, conn = wired
    session = client.post("/api/v1/sessions", json={"title": "queued"}).json()
    with client.stream("POST", f"/api/v1/sessions/{session['id']}/chat",
                       json={"content": "who am i", "model": "openassist-auto"}) as response:
        lines = response.iter_lines()
        assert "accepted" in next(lines)
        trace_id = json_mod.loads(next(lines).split("data:", 1)[1])["trace_id"]

    assert client.get(f"/api/v1/runs/{trace_id}").status_code == 200, 'the id we were just handed is not a run yet'


def test_a_rate_limit_wait_is_published_while_the_turn_is_still_running(tmp_path, monkeypatch):
    """`launch` hands `execute_task` an `on_wait` that publishes the `waiting` frame at the
    moment the chain calls it — from inside the turn, before the turn's own `done`."""
    from core.agent.loop import run as run_mod
    from core.agent.loop.outcome import RunOutcome, RunRequest

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    conn.close()
    runbus._reset_for_tests()

    async def fake_execute(conn, request, **hooks):
        hooks["on_wait"]("gpt-oss-120b", 30.0, 1_760_000_030_000)
        return RunOutcome(request.trace_id, "ok", "It opens at nine.")

    monkeypatch.setattr(run_mod, "execute_task", fake_execute)
    runbus.launch(db_path, RunRequest(text="when does it open?", trace_id="t-waits")).result(
        timeout=20)

    names = [name for name, _payload in runbus.backlog_of("t-waits")]
    assert "waiting" in names and names.index("waiting") < names.index("done"), names
    assert dict(runbus.backlog_of("t-waits"))["waiting"] == {
        "model": "gpt-oss-120b", "seconds": 30.0, "until_ms": 1_760_000_030_000,
        "reason": "rate-limited"}


def test_a_turn_that_crashes_says_why_in_a_sentence_on_its_error_frame(tmp_path, monkeypatch):
    """`launch`'s last resort published `error{error, reason: "crash"}` — the exception and a word."""
    from core.agent.loop import run as run_mod
    from core.agent.loop.outcome import RunOutcome, RunRequest

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    conn.close()
    runbus._reset_for_tests()

    async def breaks(conn, request, **hooks):
        if request.trace_id == "t-fine":
            return RunOutcome(request.trace_id, "ok", "It opens at nine.")
        raise RuntimeError("the index is locked")

    monkeypatch.setattr(run_mod, "execute_task", breaks)
    with pytest.raises(RuntimeError):
        runbus.launch(db_path, RunRequest(text="when?", trace_id="t-crash")).result(timeout=20)
    runbus.launch(db_path, RunRequest(text="when?", trace_id="t-fine")).result(timeout=20)

    crashed = dict(runbus.backlog_of("t-crash"))["error"]
    assert crashed["reason"] == "crash"
    assert crashed["error"] == "RuntimeError: the index is locked"
    assert crashed["output"] == ("This turn stopped on an unexpected error "
                                 "(RuntimeError: the index is locked).")
    with contextlib.closing(migrations.connect(db_path)) as check:
        assert check.execute("SELECT status FROM runs WHERE trace_id = 't-crash'"
                             ).fetchone()[0] == "error"
    names = [name for name, _ in runbus.backlog_of("t-fine")]
    assert "done" in names and "error" not in names


def _a_launch_that_raises(tmp_path, monkeypatch, trace_id: str, exc: Exception):
    """Launch one run whose `execute_task` raises `exc`; hand back the published error frame and the settled row."""
    from core.agent.loop import run as run_mod
    from core.agent.loop.outcome import RunRequest

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    conn.close()
    runbus._reset_for_tests()

    async def breaks(conn, request, **hooks):
        raise exc

    monkeypatch.setattr(run_mod, "execute_task", breaks)
    with pytest.raises(type(exc)):
        runbus.launch(db_path, RunRequest(text="when?", trace_id=trace_id)).result(timeout=20)
    frame = dict(runbus.backlog_of(trace_id))["error"]
    with contextlib.closing(migrations.connect(db_path)) as check:
        row = check.execute("SELECT status, output FROM runs WHERE trace_id = ?",
                            (trace_id,)).fetchone()
    return frame, row


def test_a_mint_refusal_is_reason_refused_not_crash(tmp_path, monkeypatch):
    """A turn the sentinel would not mint a capability for did not break: it was refused."""
    from core.security.turn import LaunchRefused, MintRefused

    for trace_id, exc in (("t-mint", MintRefused("t-mint was not minted a capability (denied)")),
                          ("t-launch", LaunchRefused("t-launch was refused a child capability"))):
        frame, row = _a_launch_that_raises(tmp_path, monkeypatch, trace_id, exc)
        assert frame["reason"] == "refused", frame
        assert str(exc) in frame["output"], frame
        assert "unexpected error" not in frame["output"], frame
        assert (row["status"], row["output"]) == ("error", frame["output"])


def test_any_other_exception_is_still_a_crash(tmp_path, monkeypatch):
    """The control: a refusal is told apart by its type."""
    frame, _row = _a_launch_that_raises(tmp_path, monkeypatch, "t-bug",
                                        RuntimeError("the index is locked"))
    assert frame["reason"] == "crash"
    assert "unexpected error" in frame["output"]


def test_a_bad_policy_key_is_called_a_configuration_error(tmp_path, monkeypatch):
    """A `PolicyKeyError` keeps reason `crash` and the row's `PolicyKeyError: ...` text."""
    from core.security.rails import PolicyKeyError

    exc = PolicyKeyError("agent.persona_bytes must be a positive integer, got 0")
    frame, row = _a_launch_that_raises(tmp_path, monkeypatch, "t-key", exc)
    assert frame["reason"] == "crash", frame
    assert "configuration error" in frame["output"], frame
    assert "agent.persona_bytes" in frame["output"], frame
    assert "unexpected error" not in frame["output"], frame
    assert row["output"].startswith("PolicyKeyError: agent.persona_bytes"), row


def test_a_named_run_is_queued_before_it_is_routed(tmp_path):
    """And the placeholder says `queued`, which is a status interactive runs never wrote."""
    from dataclasses import dataclass

    from core.agent.loop import runbus as runbus_mod

    @dataclass
    class Fake:
        text: str = "a long question"
        ns: str = "personal"
        tier: str = "hard"
        source: str = "chat"

    conn = fresh_db(tmp_path / "openassist.db")
    runbus_mod.queue_run(conn, Fake(), "named-early")
    row = conn.execute("SELECT status, ns, tier, task, source FROM runs "
                       "WHERE trace_id = 'named-early'").fetchone()
    assert row["status"] == "queued"
    assert row["ns"] == "personal" and row["tier"] == "hard"
    assert row["task"] == "a long question"

    # And it must not fight the real row: start_run replaces every column it wrote.
    from core.db.events import SqliteEventSink
    from core.types import Caps

    SqliteEventSink(conn).start_run("named-early", "compiled task", "work", "cheap",
                                    "claude", Caps(), 123, source="chat")
    after = conn.execute("SELECT status, ns, task FROM runs WHERE trace_id = 'named-early'"
                         ).fetchone()
    assert after["status"] == "running" and after["ns"] == "work"
    assert after["task"] == "compiled task", 'the placeholder outlived the real row'
    conn.close()


def test_a_denied_pause_stops_saying_it_is_waiting_for_you(tmp_path):
    """Found by driving the deny gate: the run closed correctly and the chat went on showing 'Paused."""
    from core.sessions import store as sessions_mod
    from core.security.approvals import close_denied_run, decide
    from core.types import now_ms

    conn = fresh_db(tmp_path / "openassist.db")
    session = sessions_mod.create(conn, title="deny")
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES ('paused', 'q', 'health', 'hard', 'claude', ?, 'needs_approval')", (now_ms(),))
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES ('paused', 'route:cloud-ask', 'health', 'cloud', "
        "'cloud-ask-needs-grant', 'because', ?)", (now_ms(),))
    conn.commit()
    sessions_mod.append(conn, session.id, "assistant",
                        "Paused: this needs your one-tap grant. Approve it in Approvals.",
                        trace_id="paused", status="needs_approval")
    # An earlier, settled answer in the same conversation must not be touched.
    sessions_mod.append(conn, session.id, "assistant", "an older answer",
                        trace_id="older", status="ok")

    decide(conn, 1, "denied", by="test:owner")
    close_denied_run(conn, 1)

    rows = sessions_mod.messages_of(conn, session.id)
    paused = next(m for m in rows if m.trace_id == "paused")
    assert paused.status == "refused"
    assert "Approve it in Approvals" not in paused.content, (
        "the conversation still offers a decision that has already been made")
    assert "Denied" in paused.content
    older = next(m for m in rows if m.trace_id == "older")
    assert older.content == "an older answer" and older.status == "ok", 'settling one turn rewrote another'
    conn.close()


def test_a_decided_ending_writes_the_reason_down(tmp_path):
    """The write side of a fix: only a CRASH used to leave an explanation behind."""
    import json

    conn = fresh_db(tmp_path / "j.db")
    try:
        operation_id = runbus._open_operation(conn, "chat", "a capped turn", "trace-1")
        runbus._close_operation(conn, operation_id, "budget_exceeded", {
            "trace_id": "trace-1", "status": "budget_exceeded",
            "output": "this turn reached OpenAssist's own per-run budget cap of 200000",
            "events": 5})

        row = conn.execute("SELECT status, detail FROM operations WHERE id = ?",
                           (operation_id,)).fetchone()
        assert row["status"] == "failed", "the row the owner sees is still a red card"
        detail = json.loads(row["detail"])
        assert detail["error"] == "budget_exceeded", 'the real verdict was discarded, so a capped run reads as a crash'
        assert "budget cap" in detail["detail"], f'no human-readable reason was written: {detail!r}'
    finally:
        conn.close()


def test_an_ok_ending_is_not_given_an_error_key(tmp_path):
    """The stamp is scoped to endings that are not ok, and that scoping is the point."""
    import json

    conn = fresh_db(tmp_path / "j.db")
    try:
        operation_id = runbus._open_operation(conn, "chat", "a paused turn", "trace-2")
        runbus._close_operation(conn, operation_id, "needs_approval", {
            "trace_id": "trace-2", "status": "needs_approval", "output": "paused"})

        row = conn.execute("SELECT status, detail FROM operations WHERE id = ?",
                           (operation_id,)).fetchone()
        assert row["status"] == "ok"
        assert "error" not in json.loads(row["detail"])
    finally:
        conn.close()


def test_an_explanation_the_caller_already_wrote_is_never_overwritten(tmp_path):
    """The exception branch's `error` is a type name and knows more than the status does."""
    import json

    conn = fresh_db(tmp_path / "j.db")
    try:
        operation_id = runbus._open_operation(conn, "chat", "a broken turn", "trace-3")
        runbus._close_operation(conn, operation_id, "error", {
            "trace_id": "trace-3", "error": "TimeoutError", "detail": "hostd never answered"})

        detail = json.loads(conn.execute(
            "SELECT detail FROM operations WHERE id = ?", (operation_id,)).fetchone()["detail"])
        assert detail["error"] == "TimeoutError"
        assert detail["detail"] == "hostd never answered"
    finally:
        conn.close()


# "Step 18 of 75" is two claims and a client can honestly make neither.


def test_a_step_number_counts_what_the_ceiling_counts():
    """Only tool calls advance it, because `max_tool_calls` is what it is measured against."""
    runbus._reset_for_tests()
    runbus.publish("s1", "span", {"kind": "tool_call", "tool": "Bash"})
    runbus.publish("s1", "span", {"kind": "model_call", "model": "qwen3.8"})
    runbus.publish("s1", "span", {"kind": "thinking", "text": "hm"})
    runbus.publish("s1", "span", {"kind": "tool_call", "tool": "Read"})

    steps = [payload.get("step") for _, payload in runbus.backlog_of("s1")]
    assert steps == [1, None, None, 2]


def test_the_step_number_rides_on_the_frame_so_a_replay_keeps_it():
    """A late subscriber replays a trimmed history."""
    runbus._reset_for_tests()
    for i in range(runbus._RING + 20):
        runbus.publish("s2", "span", {"kind": "tool_call", "n": i})

    frames = runbus.backlog_of("s2")
    assert frames[-1][1]["step"] == runbus._RING + 20
    assert frames[-1][1]["step"] > len(frames), (
        "the step number was recomputed from the surviving frames rather than assigned "
        "when the step happened")


def test_a_resumed_run_keeps_counting_where_it_stopped():
    """A pause is the only thing that ends a stream and is not the end of the work."""
    runbus._reset_for_tests()
    runbus.reopen("s3", 40)
    runbus.publish("s3", "span", {"kind": "tool_call", "tool": "Bash"})

    steps = [p.get("step") for n, p in runbus.backlog_of("s3") if n == "span"]
    assert steps == [41]


@pytest.mark.parametrize("before,first_step,steps", [
    (0, 41, [41, 42]),          # the agent numbers its own calls on a resumed leg; the console republishes them
    (2, None, [1, 2, 3]),       # `reopen` takes a floor, not an assignment
])
def test_reopen_keeps_a_relayed_ordinal_and_never_rewinds_a_live_counter(before, first_step, steps):
    runbus._reset_for_tests()
    for _ in range(before):
        runbus.publish("s", "span", {"kind": "tool_call"})
    runbus.reopen("s")
    runbus.publish("s", "span", {"kind": "tool_call", **({"step": first_step} if first_step else {})})
    if first_step:
        runbus.publish("s", "span", {"kind": "tool_call"})
    assert [p.get("step") for n, p in runbus.backlog_of("s") if n == "span"] == steps


def test_wait_survives_a_star_import():
    """`wait()` is read off the module as `runbus_mod.wait` by the OpenAI-compat shim."""
    namespace: dict = {}
    exec("from core.agent.loop.runbus import *", namespace)  # noqa: S102
    assert "wait" in namespace, 'runbus.wait() is read off the module but is missing from __all__'


def test_a_crash_explanation_replaces_a_previous_legs_pause_sentence(tmp_path):
    runbus._reset_for_tests()
    conn = fresh_db(tmp_path / "openassist.db")
    from core.agent.loop.outcome import RunRequest
    runbus.queue_run(conn, RunRequest(text="x", trace_id="t-s1"), "t-s1")
    conn.execute("UPDATE runs SET status = 'running', output = 'waiting for approval' "
                 "WHERE trace_id = 't-s1'")
    conn.commit()
    runbus.settle_run(conn, "t-s1", "error", "ValueError: boom")
    assert conn.execute("SELECT status, output FROM runs WHERE trace_id = 't-s1'"
                        ).fetchone()[:] == ("error", "ValueError: boom")
    runbus.queue_run(conn, RunRequest(text="x", trace_id="t-s2"), "t-s2")
    conn.execute("UPDATE runs SET status = 'running', output = 'kept' WHERE trace_id = 't-s2'")
    conn.commit()
    runbus.settle_run(conn, "t-s2", "error", None)
    assert conn.execute("SELECT output FROM runs WHERE trace_id = 't-s2'").fetchone()[0] == "kept"
    conn.close()


def test_a_cancelled_future_does_not_turn_a_finished_run_into_an_error(tmp_path, monkeypatch):
    import threading
    from core.agent.loop import run as run_mod
    from core.agent.loop.outcome import RunOutcome, RunRequest

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    conn.close()
    runbus._reset_for_tests()
    gate = threading.Event()

    async def slow(conn, request, **hooks):
        gate.wait(10)
        return RunOutcome(request.trace_id, "ok", "fine")

    monkeypatch.setattr(run_mod, "execute_task", slow)
    future = runbus.launch(db_path, RunRequest(text="x", trace_id="t-cf"))
    assert future.cancel()
    gate.set()
    deadline = time.monotonic() + 20
    while runbus.terminal_frame("t-cf") is None and time.monotonic() < deadline:
        time.sleep(0.02)
    time.sleep(0.2)
    assert [n for n, _ in runbus.backlog_of("t-cf")][-1] == "done"
    assert runbus.terminal_frame("t-cf")[0] == "done"
    with contextlib.closing(migrations.connect(db_path)) as check:
        assert check.execute("SELECT status FROM operations WHERE trace_id = 't-cf'"
                             ).fetchone()[0] == "ok"


def test_a_closed_loop_subscriber_is_dropped_so_the_finished_topic_is_collected():
    runbus._reset_for_tests()

    class DeadLoop:
        def call_soon_threadsafe(self, *_args):
            raise RuntimeError("Event loop is closed")

    with runbus._LOCK:
        runbus._topic("t-gc").subs.append((DeadLoop(), asyncio.Queue()))
    runbus.publish("t-gc", "done", {})
    assert runbus._TOPICS["t-gc"].subs == []
    runbus._TOPICS["t-gc"].finished_ms -= runbus._TOPIC_TTL_MS + 1
    runbus._gc()
    assert "t-gc" not in runbus._TOPICS


@pytest.fixture
def queued(tmp_path, monkeypatch):
    """A turn `t-a` running and held in one conversation; `launch_b()` queues `t-b` behind it."""
    import threading
    from dataclasses import dataclass

    from core.agent.loop.outcome import RunOutcome
    from core.sessions import store as sessions_mod

    @dataclass
    class Req:
        trace_id: str
        text: str = "q"
        ns: str = "personal"
        tier: str = "hard"
        source: str = "chat"

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setattr(runbus.subagents_mod, "SLICE_S", 0.05)
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    conv = sessions_mod.create(conn, title="q").id
    release, a_in = threading.Event(), threading.Event()

    async def fake_execute(own, request, **_kw):
        a_in.set()
        await asyncio.get_running_loop().run_in_executor(None, release.wait, 10)
        return RunOutcome(request.trace_id, "ok", "done")

    monkeypatch.setattr("core.agent.loop.run.execute_task", fake_execute)
    first = runbus.launch(db_path, Req("t-a"), conversation_id=conv)
    assert a_in.wait(5)
    try:
        yield conn, first, lambda: runbus.launch(db_path, Req("t-b"), conversation_id=conv)
    finally:
        release.set()
        first.result(timeout=10)


def test_a_stop_on_a_turn_waiting_behind_another_ends_it_while_the_first_still_runs(queued):
    """B queues behind A in one conversation; the stop on B is heard in the queue."""
    from core.runs import cancel as cancel_mod

    conn, first, launch_b = queued
    second = launch_b()
    time.sleep(0.2)
    cancel_mod.request(conn, "t-b")
    assert second.result(timeout=3).status == "cancelled"
    assert not first.done()
    assert conn.execute("SELECT status FROM runs WHERE trace_id='t-b'").fetchone()[0] == "cancelled"


def test_a_database_error_while_queued_still_settles_the_turn(queued, monkeypatch):
    """The queued wait polls the stop flag; if that read raises, B errors out, not hangs."""
    from core.runs import cancel as cancel_mod

    def broken(*_a, **_k):
        raise sqlite3.OperationalError("database is locked")

    conn, first, launch_b = queued
    monkeypatch.setattr(cancel_mod, "requested", broken)
    with pytest.raises(sqlite3.OperationalError):
        launch_b().result(timeout=3)
    assert not first.done()
    assert conn.execute("SELECT status FROM runs WHERE trace_id='t-b'").fetchone()[0] == "error"


def test_live_topics_names_each_run_still_going_and_what_its_last_frame_was():
    """The Overview's glow: a run whose last frame is `routed` or `delta` is mid model call, and a finished run is not listed."""
    runbus._reset_for_tests()
    runbus.register("quiet")
    runbus.register("thinking")
    runbus.publish("thinking", "routed", {"model": "anthropic/claude-sonnet"})
    runbus.publish("thinking", "delta", {"label": "answer", "channel": "text", "block": "b1", "text": "He"})
    runbus.register("landed")
    runbus.publish("landed", "routed", {"model": "ollama-local/qwen"})
    runbus.publish("landed", "span", {"kind": "model_call"})
    runbus.register("over")
    runbus.publish("over", "done", {"status": "ok"})

    got = {row["trace_id"]: row for row in runbus.live_topics()}

    assert set(got) == {"quiet", "thinking", "landed"}
    assert (got["thinking"]["last"], got["thinking"]["model"]) == ("delta", "anthropic/claude-sonnet")
    assert (got["landed"]["last"], got["landed"]["model"]) == ("span", "ollama-local/qwen")
    assert got["quiet"] == {"trace_id": "quiet", "last": None, "model": None, "tool": None, "plugin": None, "tool_span": None, "tool_ts": None}


def _started(trace_id, span, tool):
    runbus.publish_tool_started(trace_id, runbus.tool_started_frame(trace_id, span, tool))


def test_a_tool_call_that_began_is_named_on_its_run_until_its_own_row_lands_or_the_model_speaks_again():
    """The Overview's "busy · <tool>": a stored span exists only when its call ENDS, so the start is a frame of its own, held in memory beside the others."""
    runbus._reset_for_tests()
    for name in ("in-room", "in-shell", "landed", "thinking-again", "never-began"):
        runbus.register(name)
        runbus.publish(name, "routed", {"model": "m"})
    _started("in-room", "c1", "mcp__gmail__search_messages")
    _started("in-shell", "c2", "bash")
    _started("landed", "c3", "web_fetch")
    runbus.publish("landed", "span", {"kind": "tool_call", "span_id": "c3", "trace_id": "landed"})
    _started("thinking-again", "c4", "bash")
    runbus.publish("thinking-again", "delta", {"label": "answer", "channel": "text", "block": "b", "text": "ok"})

    got = {row["trace_id"]: row for row in runbus.live_topics()}

    assert (got["in-room"]["tool"], got["in-room"]["plugin"], got["in-room"]["tool_span"], got["in-room"]["last"]) == ("mcp__gmail__search_messages", "gmail", "c1", "tool_started")
    assert (got["in-shell"]["tool"], got["in-shell"]["plugin"]) == ("bash", None)
    assert isinstance(got["in-room"]["tool_ts"], int)
    for name in ("landed", "thinking-again", "never-began"):
        assert (got[name]["tool"], got[name]["plugin"], got[name]["tool_span"], got[name]["tool_ts"]) == (None, None, None, None), name


def test_the_second_of_two_calls_in_a_turn_is_the_one_named_and_a_call_a_span_already_ended_is_not_revived():
    runbus._reset_for_tests()
    runbus.register("t")
    _started("t", "c1", "bash")
    runbus.publish("t", "span", {"kind": "tool_call", "span_id": "c1", "trace_id": "t"})
    _started("t", "c2", "web_search")
    assert runbus.live_topics()[0]["tool_span"] == "c2"
    runbus.publish("t", "span", {"kind": "tool_call", "span_id": "c2", "trace_id": "t"})
    assert runbus.live_topics()[0]["tool"] is None


def test_a_call_that_settled_without_running_is_no_longer_named_and_the_one_before_it_is_not_revived():
    """The retract frame: a call the gate held or refused, or the critic sent back, has begun and will never run, so its dot must not wait on while the critic reads it."""
    runbus._reset_for_tests()
    runbus.register("t")
    _started("t", "c1", "bash")
    runbus.publish("t", "tool_settled", runbus.tool_settled_frame("t", "c1"))
    assert runbus.live_topics()[0]["tool"] is None and runbus.live_topics()[0]["last"] == "tool_settled"
    _started("t", "c2", "mcp__gmail__create_draft")
    assert runbus.live_topics()[0]["tool_span"] == "c2"
    runbus.publish("t", "tool_settled", runbus.tool_settled_frame("t", "c2"))
    assert runbus.live_topics()[0]["tool_span"] is None, "the call before it was settled too, and is not what the run is in"
    runbus.publish_tool_settled("never-heard-of", runbus.tool_settled_frame("never-heard-of", "c9"))
    assert [row["trace_id"] for row in runbus.live_topics()] == ["t"], "a settle for a run this process never ran makes no topic"


def test_a_settle_for_another_call_leaves_the_one_in_flight_in_flight():
    runbus._reset_for_tests()
    runbus.register("t")
    _started("t", "c1", "bash")
    runbus.publish("t", "tool_settled", runbus.tool_settled_frame("t", "other"))
    assert runbus.live_topics()[0]["tool_span"] == "c1"


def test_a_tool_start_for_a_run_this_process_never_heard_of_makes_no_topic_to_read_as_live_for_ever():
    runbus._reset_for_tests()
    _started("stranger", "c1", "bash")
    assert runbus.live_topics() == [] and not runbus.is_live("stranger")


def test_a_tool_start_is_in_the_ring_for_a_returning_tab():
    runbus._reset_for_tests()
    runbus.register("t")
    _started("t", "c1", "bash")
    ((name, frame),) = runbus.backlog_of("t")
    assert name == "tool_started" and frame["span_id"] == "c1" and name in runbus.TURN_FRAMES


def test_a_lost_question_link_is_logged_where_the_run_row_still_lands(tmp_path, caplog):
    """A run row without its question link costs a held plan its question link and a tab that never heard the answer its run, so the lost write is said."""
    from core.agent.loop.outcome import RunRequest

    conn = fresh_db(tmp_path / "anchor.db")
    conn.execute("CREATE TRIGGER no_link BEFORE UPDATE OF anchor_message_id ON runs BEGIN SELECT RAISE(ABORT, 'database is locked'); END")
    conn.commit()
    with caplog.at_level("WARNING", logger="core.agent.loop.runbus"):
        runbus.queue_run(conn, RunRequest(text="q", trace_id="t-link"), "t-link", anchor_message_id=7)
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 't-link'").fetchone()[0] == "queued"
    assert any("t-link" in r.getMessage() and "question" in r.getMessage() for r in caplog.records)
