"""Eight ways a client and a run can come apart, as assertions about observable behaviour."""

from __future__ import annotations

import asyncio
import json
import threading

import pytest
from fastapi.testclient import TestClient

from core.agent.loop import runbus
from core.api import create_app
from tests.doubles import fresh_db
from core.types import now_ms

TOKEN = "connection-scenarios-token"

# A pid that will not exist.
DEAD_PID = 4_000_001

# Words that would constitute telling a subscriber it missed something.
_LOSS_WORDS = ("gap", "drop", "lost", "missed", "truncat", "overflow", "elided", "skipped")


def _loss_signal(frames: list[tuple[str, object]]) -> tuple[str, object] | None:
    """The first frame by which a subscriber could learn frames were lost, if any."""
    for name, payload in frames:
        if any(word in name.lower() for word in _LOSS_WORDS):
            return (name, payload)
        if isinstance(payload, dict):
            for key, value in payload.items():
                if any(word in key.lower() for word in _LOSS_WORDS) and value:
                    return (name, payload)
    return None


def _collect(trace_id: str) -> list[tuple[str, object]]:
    """Everything one subscriber sees, from wherever the run has got to, to its end."""

    async def drive():
        return [frame async for frame in runbus.follow(trace_id)]

    return asyncio.run(drive())


@pytest.fixture
def app(tmp_path, monkeypatch):
    """The real API over a real database."""
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)

    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    runbus._reset_for_tests()

    client = TestClient(create_app(db_path))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, conn
    conn.close()
    runbus._reset_for_tests()


def _run_row(conn, trace_id: str, status: str = "running", output: str | None = None):
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, output) "
        "VALUES (?, ?, 'work', 'hard', 'claude', ?, ?, ?)",
        (trace_id, "send the quarterly note", now_ms(), status, output))
    conn.commit()


def _approval_row(conn, trace_id: str, *, tool: str = "Bash",
                  digest: str = "rm -rf ~/notes") -> int:
    cursor = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES (?, ?, 'work', ?, 'irreversible', 'irreversible', ?, ?)",
        (trace_id, f"span-{trace_id}", tool, now_ms(), digest))
    conn.commit()
    return int(cursor.lastrowid)


#
# The uncovered one, and the one that fails.

def test_a_subscriber_that_missed_frames_is_told_they_were_lost():
    """The rolled ring. A deep run overflows the 4,000-frame ring."""
    runbus._reset_for_tests()
    overflow = 120
    published = runbus._RING + overflow

    runbus.publish("s6", "routed", {"model": "opus"})
    for i in range(published):
        runbus.publish("s6", "span", {"n": i})
    runbus.publish("s6", "done", {"status": "ok"})

    seen = _collect("s6")
    spans = [payload["n"] for name, payload in seen if name == "span"]

    # The precondition, asserted rather than assumed: if the ring did not actually roll,
    # this test proves nothing and should say so instead of passing.
    assert len(spans) < published, f'the ring did not roll — {len(spans)} of {published} spans survived'

    missing = published - len(spans)
    assert _loss_signal(seen) is not None, (
        f"the ring dropped {missing} of {published} frames and the subscriber was told "
        f"nothing: it received {len(seen)} frames "
        f"({sorted({name for name, _ in seen})}), none of which reports a gap. A client "
        f"that reconnects to a deep run cannot distinguish this short stream from a whole "
        f"one, and the rule is that a short stream must never be shown as if it were "
        f"whole. "
        f"core/agent/loop/runbus.py:publish trims with frames[:1] + frames[-(_RING-1):] and keeps no "
        f"record of the trim.")


def test_the_gap_in_a_rolled_ring_is_between_the_first_frame_and_the_rest():
    """The rolled ring, the other half: WHERE the gap is, so a fix reports the right thing."""
    runbus._reset_for_tests()
    published = runbus._RING + 200
    runbus.publish("s6b", "routed", {"model": "opus"})
    for i in range(published):
        runbus.publish("s6b", "span", {"n": i})

    frames = runbus.backlog_of("s6b")
    assert frames[0][0] == "routed", "the routing decision was dropped"

    spans = [payload["n"] for name, payload in frames if name == "span"]
    assert spans, "no spans survived at all"
    assert spans[0] > 0, 'expected the surviving spans to start partway through the run'
    assert spans == list(range(spans[0], spans[0] + len(spans))), 'the surviving spans are not contiguous'


def test_an_approval_raised_while_nobody_is_watching_waits_undecided(app):
    """The 3am clause."""
    client, conn = app
    _run_row(conn, "s8-night")

    # Nobody is subscribed. This is the whole point: the frames are published into an
    # empty room.
    assert not runbus._topic("s8-night").subs

    approval_id = _approval_row(conn, "s8-night", digest="git push --force origin main")
    conn.execute("UPDATE runs SET status = 'needs_approval', output = ? WHERE trace_id = ?",
                 ("paused on an irreversible action", "s8-night"))
    conn.commit()
    runbus.publish("s8-night", "done",
                   {"status": "needs_approval", "approval_id": approval_id})

    from core.security import approvals as audit

    waiting = audit.pending_approvals(conn)
    assert [row["id"] for row in waiting] == [approval_id], (
        "the approval raised while the client was disconnected is not in the queue a "
        "human reads — it waited in a room with no door")

    row = conn.execute("SELECT decision, decided_at, decided_by FROM approvals WHERE id = ?",
                       (approval_id,)).fetchone()
    assert row["decision"] is None and row["decided_at"] is None, (
        f"the approval decided itself while nobody was watching: "
        f"decision={row['decision']!r} by={row['decided_by']!r}. CLAUDE.md: it waits, it "
        f"never self-approves, and the critic annotates but has no authority.")

    # And the returning human can see it over the wire, not just in the table.
    listed = client.get("/api/v1/approvals").json()
    assert approval_id in [item["id"] for item in listed], 'GET /api/v1/approvals does not offer the overnight approval'


def test_the_returning_client_learns_the_run_is_paused_not_that_it_is_still_running(app):
    """The 3am clause, reconnecting inside the warm window."""
    client, conn = app
    _run_row(conn, "s8-back")
    runbus.publish("s8-back", "routed", {"model": "opus"})

    async def attach_then_leave():
        agen = runbus.follow("s8-back")
        async for _frame in agen:
            break                       # one frame, then the tab closes
        await agen.aclose()

    asyncio.run(attach_then_leave())
    assert not runbus._topic("s8-back").subs, 'the departed subscriber is still registered'

    approval_id = _approval_row(conn, "s8-back")
    conn.execute("UPDATE runs SET status = 'needs_approval' WHERE trace_id = ?",
                 ("s8-back",))
    conn.commit()
    runbus.publish("s8-back", "done",
                   {"status": "needs_approval", "approval_id": approval_id})

    names = [name for name, _ in _collect("s8-back")]
    payloads = [payload for _n, payload in _collect("s8-back")]
    assert "done" in names, f"the reconnecting tab never reached a terminal frame: {names}"
    assert any(isinstance(p, dict) and p.get("status") == "needs_approval"
               for p in payloads), (
        f"a client that reconnected after the pause was never told the run is waiting on "
        f"it. It received: {payloads!r}")


def test_a_client_returning_after_the_ring_was_forgotten_is_answered_not_left_hanging(app):
    """The 3am clause at its real timing, which is where the name comes from. THIS FAILS TODAY."""
    client, conn = app
    _run_row(conn, "s8-dawn", status="needs_approval",
             output="paused: irreversible action needs you")
    approval_id = _approval_row(conn, "s8-dawn")
    runbus.publish("s8-dawn", "done",
                   {"status": "needs_approval", "approval_id": approval_id})

    # Morning: the process has forgotten every topic it was holding in memory. A restart
    # does this to every run at once.
    runbus._reset_for_tests()
    assert runbus.backlog_of("s8-dawn") == []

    async def bounded():
        return await asyncio.wait_for(_async_collect("s8-dawn"), timeout=3.0)

    try:
        frames = asyncio.run(bounded())
    except (asyncio.TimeoutError, TimeoutError):
        pytest.fail(
            "a subscriber to a run the ring has forgotten waits for ever. The run row is "
            "right there in the database with status 'needs_approval', and "
            "core/api/v1.py:2400-2411 has a branch to serve it — but `runbus.follow` never "
            "returns for a trace with no topic, so `if not seen:` is unreachable and the "
            "SSE hangs open. The tab shows 'reattaching…' (useChatTurn.ts:84) until it is "
            "closed, and every hung stream holds a connection.")

    assert frames == [], f'`follow` invented frames for a run this process has never heard of: {frames!r}.'

    from core.security import approvals as audit

    still = audit.pending_approvals(conn)
    assert [row["id"] for row in still] == [approval_id], 'the approval fell out of the actionable queue overnight'


def test_frames_arrive_in_the_order_they_were_published(app):
    """The baseline: a subscriber that stays attached sees every frame, in order."""
    client, conn = app
    _run_row(conn, "s1")

    published = [("routed", {"model": "opus"}), ("span", {"n": 0}), ("span", {"n": 1}),
                 ("done", {"status": "ok"})]
    for name, payload in published:
        runbus.publish("s1", name, payload)

    assert _collect("s1") == published, "the bus reordered or dropped a frame"


def test_a_run_reaches_its_end_with_no_subscriber_attached_at_all(app):
    """The client hangs up, or never comes back."""
    client, conn = app
    _run_row(conn, "s2")

    runbus.publish("s2", "routed", {"model": "opus"})
    runbus.publish("s2", "span", {"n": 0})
    runbus.publish("s2", "done", {"status": "ok", "output": "forty two"})

    assert not runbus.is_live("s2"), "the run is still marked live after its terminal frame"
    terminal = runbus.terminal_frame("s2")
    assert terminal is not None and terminal[0] == "done"
    assert terminal[1]["output"] == "forty two", 'the answer nobody was listening for was not kept'


def test_two_subscribers_on_one_run_receive_identical_frames(app):
    """Two tabs, or a tab and the run-detail screen."""
    client, conn = app
    _run_row(conn, "s4")
    for i in range(5):
        runbus.publish("s4", "span", {"n": i})
    runbus.publish("s4", "done", {"status": "ok"})

    async def both():
        return await asyncio.gather(
            _async_collect("s4"), _async_collect("s4"))

    first, second = asyncio.run(both())
    assert first == second, "two subscribers to one run were told different things"
    assert [name for name, _ in first] == ["span"] * 5 + ["done"]


async def _async_collect(trace_id: str) -> list[tuple[str, object]]:
    return [frame async for frame in runbus.follow(trace_id)]


def test_the_endpoint_answers_a_returning_client_from_the_database(app):
    """The 3am clause's endpoint half — the promise in `GET /runs/{trace_id}/stream`'s own docstring."""
    client, conn = app
    _run_row(conn, "s8-http", status="needs_approval",
             output="paused: irreversible action needs you")
    approval_id = _approval_row(conn, "s8-http")
    runbus.publish("s8-http", "done",
                   {"status": "needs_approval", "approval_id": approval_id})

    runbus._reset_for_tests()          # the restart, forgetting every topic at once
    assert runbus.backlog_of("s8-http") == []

    with client.stream("GET", "/api/v1/runs/s8-http/stream",
                       headers={"Authorization": f"Bearer {TOKEN}"}) as response:
        assert response.status_code == 200
        body = "".join(response.iter_text())

    assert "event:" in body, f"the stream said nothing at all: {body!r}"
    # A terminal frame, or the client cannot tell finished from still-going -- which is the
    # difference between showing the answer and showing a spinner for ever.
    assert any(f"event: {name}" in body for name in runbus.TERMINAL), 'no terminal frame'
    assert "needs_approval" in body, f"the run's actual state never reached the client: {body!r}"


def test_reconnecting_mid_run_loses_no_frame_and_repeats_none_at_the_seam():
    """The reconnect, with the concurrency that makes it worth testing."""
    runbus._reset_for_tests()
    total = 400
    started = threading.Event()

    def worker():
        started.wait(timeout=5)
        for i in range(total):
            runbus.publish("s5", "span", {"n": i})
        runbus.publish("s5", "done", {"status": "ok"})

    thread = threading.Thread(target=worker, daemon=True)

    async def drive():
        thread.start()
        # Registered first, because production does: `runbus.launch` registers the topic before starting the
        # worker, precisely so a subscriber arriving before the first frame is not mistaken for one asking
        # about a run this process never heard of .
        runbus.register("s5")
        # Attach first, then release the worker: the subscriber is live for some frames
        # and replaying others, and which is which is genuinely racy.
        agen = runbus.follow("s5")
        seen: list[tuple[str, object]] = []

        async def reader():
            async for frame in agen:
                seen.append(frame)

        task = asyncio.create_task(reader())
        await asyncio.sleep(0)
        started.set()
        await asyncio.wait_for(task, timeout=30)
        return seen

    seen = asyncio.run(drive())
    thread.join(timeout=5)

    spans = [payload["n"] for name, payload in seen if name == "span"]
    assert spans == list(range(total)), f'the replay-to-live handover is not seamless: got {len(spans)} spans'


def test_a_run_whose_process_died_does_not_stay_running_forever(app):
    """The dead process. The server restarts mid-run."""
    from core.agent.loop import reap as activity_mod

    client, conn = app
    _run_row(conn, "s7")
    conn.execute(
        "INSERT INTO operations (kind, label, started_ms, status, pid, updated_ms, "
        "trace_id) VALUES ('chat', 'a turn', ?, 'running', ?, ?, 's7')",
        (now_ms(), DEAD_PID, now_ms()))
    conn.commit()

    reaped = activity_mod.reap_orphans(conn)
    assert "s7" in reaped, f'a run owned by a pid that does not exist was left running; reaped={reaped}'

    row = conn.execute("SELECT status, output FROM runs WHERE trace_id = 's7'").fetchone()
    assert row["status"] != "running", "the run still claims to be in flight"
    # In words the owner can read: the process id is the log's evidence (`reap_orphans` logs it), not a sentence for a chat.
    assert row["output"] and "stopped while this was running" in row["output"] and str(DEAD_PID) not in row["output"], (
        f"the run was closed without saying why — output={row['output']!r}. A run that "
        f"ends with no reason is indistinguishable from one that was never asked.")


def test_one_orphans_crash_row_failure_does_not_stop_the_others_being_closed(
        app, monkeypatch, caplog):
    """`reap_orphans` runs at `openassist serve` startup — a database error writing one trace's crash row."""
    import logging
    import sqlite3

    from core.agent.loop import replay as replay_mod
    from core.agent.loop import reap as activity_mod

    client, conn = app
    for trace_id in ("s-bad", "s-good"):
        _run_row(conn, trace_id)
        conn.execute(
            "INSERT INTO operations (kind, label, started_ms, status, pid, updated_ms, "
            "trace_id) VALUES ('chat', 'a turn', ?, 'running', ?, ?, ?)",
            (now_ms(), DEAD_PID, now_ms(), trace_id))
    conn.commit()

    real = replay_mod.record_crash_terminal

    def flaky(c, trace_id):
        if trace_id == "s-bad":
            raise sqlite3.Error("disk I/O error")
        return real(c, trace_id)

    monkeypatch.setattr(replay_mod, "record_crash_terminal", flaky)

    with caplog.at_level(logging.ERROR):
        reaped = activity_mod.reap_orphans(conn)

    assert sorted(reaped) == ["s-bad", "s-good"], (
        f"one trace's crash-row failure must not stop the others from being reaped: {reaped}")
    statuses = {r["trace_id"]: r["status"] for r in conn.execute(
        "SELECT trace_id, status FROM runs WHERE trace_id IN ('s-bad', 's-good')").fetchall()}
    assert statuses == {"s-bad": "abandoned", "s-good": "abandoned"}
    assert any("s-bad" in rec.message for rec in caplog.records), 'the failure must be logged loudly, naming the trace'


def test_the_stream_of_a_run_that_never_existed_is_a_404_not_an_empty_success(app):
    """The boundary either side of every scenario above."""
    client, conn = app
    assert client.get("/api/v1/runs/no-such-trace/stream").status_code == 404


def test_a_subscriber_whose_loop_is_gone_cannot_take_the_run_down_with_it(app):
    """The tab closed between `publish` taking the lock and the frame being delivered."""
    client, conn = app

    class ClosedLoop:
        def call_soon_threadsafe(self, *_args):
            raise RuntimeError("Event loop is closed")

    with runbus._LOCK:
        runbus._topic("dead").subs.append((ClosedLoop(), asyncio.Queue()))

    runbus.publish("dead", "span", {"n": 1})          # must not raise
    assert runbus.backlog_of("dead") == [("span", {"n": 1})]


def test_every_frame_the_bus_publishes_survives_json_encoding(app):
    """Both faces serialise these frames to SSE."""
    client, conn = app
    _run_row(conn, "enc")
    runbus.publish("enc", "routed", {"model": "opus", "rules_fired": ["cloud-never", "offline"],
                                     "local_only": False, "compiler": None})
    runbus.publish("enc", "done", {"status": "ok"})

    for name, payload in runbus.backlog_of("enc"):
        json.dumps({"event": name, "data": payload})
