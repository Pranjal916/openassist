"""A turn that runs in the room and renders in the door."""

from __future__ import annotations

import concurrent.futures
import contextlib
import json
import os
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from core.db import migrate as migrations
from core.agent.loop import frames as frames_mod, relay as relay_mod, runbus as runbus_mod
from core.agent.loop.outcome import RunRequest
from tests.doubles import fresh_db, shown

pytestmark = pytest.mark.slow

REPO = Path(__file__).resolve().parents[2]
TOKEN = "the-shared-cell-bearer-not-a-real-secret"


def _free_port() -> int:
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


#: A frame name that is no frame: the room's stream waits here until the `threading.Event` in its
#: place is set, which is how a test holds a leg open for as long as it likes.
HOLD = "__hold__"


class _ARoom:
    """A stand-in room: it takes a turn and streams back frames somebody chose.

    A REAL SOCKET AND THE REAL CLIENT, because the seam is the subject. What it does NOT
    do is run a model — the loop is covered where the loop lives, and a live turn here
    would make this test about Ollama.
    """

    def __init__(self, frames: list[tuple[str, dict]], *, hang_up_after: int | None = None):
        self.frames, self.hang_up_after = frames, hang_up_after
        self.posted: list[dict] = []
        room = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):                                        # noqa: N802
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                room.posted.append(json.loads(body or b"{}"))
                payload = json.dumps({"trace_id": "t-1", "accepted": True}).encode()
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)

            def do_GET(self):                                         # noqa: N802
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.end_headers()
                for index, (name, data) in enumerate(room.frames):
                    if room.hang_up_after is not None and index >= room.hang_up_after:
                        break
                    if name == HOLD:                  # a leg that is still working: wait for the test
                        data.wait(30)
                        continue
                    self.wfile.write(frames_mod.sse(name, data))
                    self.wfile.flush()

            def log_message(self, *_a):                               # noqa: A003
                return

        self.server = HTTPServer(("127.0.0.1", 0), Handler)

    def __enter__(self):
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        return f"http://127.0.0.1:{self.server.server_address[1]}"

    def __exit__(self, *_):
        self.server.shutdown()


@pytest.fixture()
def wired(tmp_path, monkeypatch):
    """A door database, and the room's address in the environment."""

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_CELL_TOKEN", TOKEN)
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    try:
        yield db_path, conn
    finally:
        conn.close()


def _a_turn(trace_id: str = "t-1") -> RunRequest:
    return RunRequest(text="what did I say?", trace_id=trace_id, dry_run=True)


def _collect(trace_id: str) -> list[tuple[str, dict]]:
    """Everything the door's own bus has for this turn, in order."""
    return list(runbus_mod.backlog_of(trace_id))


def test_words_reach_the_door_before_the_turn_ends(wired):
    """A delta published in the room has to appear on the door's bus STRICTLY BEFORE the terminal frame."""
    db_path, _conn = wired
    room = _ARoom([("accepted", {"trace_id": "t-1"}),
                   ("delta", {"label": "answer", "channel": "text", "block": "b",
                              "text": "hel"}),
                   ("delta", {"label": "answer", "channel": "text", "block": "b",
                              "text": "lo"}),
                   ("done", {"trace_id": "t-1", "status": "ok", "output": "hello"})])
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            future = relay_mod.launch_in_the_room(db_path, _a_turn(), kind="chat")
            outcome = future.result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)

    names = [name for name, _ in _collect("t-1")]
    assert "delta" in names, f"no words reached the door: {names}"
    assert names.index("delta") < names.index("done"), f'the answer arrived only with the ending: {names}'
    assert outcome.status == "ok" and outcome.output == "hello"
    assert names.count("accepted") == 0, "the room's `accepted` was republished, so a client sees two runs starting"


def test_the_door_writes_the_transcript_not_the_room(wired):
    """The room runs with `finish=None`, so the transcript is the door's."""
    db_path, conn = wired
    seen: list = []

    def bookkeeping(work_conn, outcome):
        seen.append((outcome.trace_id, outcome.status, outcome.output))
        return {"cost": 0.0}

    room = _ARoom([("done", {"trace_id": "t-1", "status": "ok", "output": "the answer"})])
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            relay_mod.launch_in_the_room(db_path, _a_turn(),
                                         finish=bookkeeping).result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)

    assert seen == [("t-1", "ok", "the answer")], seen
    done = [payload for name, payload in _collect("t-1") if name == "done"]
    assert done and done[-1].get("cost") == 0.0, (
        "the door's own bookkeeping was not merged into the frame the client sees")


def test_a_relay_that_dies_after_the_turn_still_lands_the_transcript(wired):
    """The room writes the run row before the door hears anything."""
    db_path, conn = wired
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, output) "
        "VALUES ('t-1', 'q', 'work', 'cheap', 'x', 0, 'ok', 'the durable answer')")
    conn.commit()
    wrote: list = []

    room = _ARoom([("delta", {"label": "answer", "channel": "text", "block": "b",
                              "text": "par"})], hang_up_after=1)
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            outcome = relay_mod.launch_in_the_room(
                db_path, _a_turn(),
                finish=lambda c, o: wrote.append(o.output) or {}).result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)

    assert outcome.output == "the durable answer", (
        "the door invented an outcome instead of reading the row the room wrote")
    assert wrote == ["the durable answer"]
    names = [name for name, _ in _collect("t-1")]
    assert "lost" in names, "the reader was not told frames had been missed"
    assert names[-1] == "done", f"the stream ended on something that ends nothing: {names}"


def test_a_room_that_will_not_take_the_turn_says_so_and_settles_the_row(wired):
    """A POST that does not land is not a turn in limbo: the row closes, the caller's future resolves."""
    db_path, conn = wired
    os.environ["OPENASSIST_CELL_URL"] = "http://127.0.0.1:1"
    try:
        future = relay_mod.launch_in_the_room(db_path, _a_turn())
        outcome = future.result(timeout=30)
    finally:
        os.environ.pop("OPENASSIST_CELL_URL", None)

    assert outcome.status == "error"
    assert "did not take this turn" in outcome.output
    names = [name for name, _ in _collect("t-1")]
    assert names and names[-1] == "done"


def test_the_request_the_room_gets_is_the_one_the_door_built(wired):
    """It crosses as JSON and comes back as a `RunRequest` on the far side."""
    db_path, _conn = wired
    room = _ARoom([("done", {"trace_id": "t-1", "status": "ok", "output": ""})])
    asked = RunRequest(text="hello", trace_id="t-1", allow_cloud=False, unattended=True,
                       dry_run=True)
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            relay_mod.launch_in_the_room(db_path, asked, kind="chat",
                                         conversation_id="c-1").result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)

    posted = room.posted[-1]
    assert posted["conversation_id"] == "c-1" and posted["kind"] == "chat"
    assert RunRequest.from_dict(posted["request"]) == asked, (
        "the turn the room was asked to run is not the turn the door built")


def test_the_topic_is_there_before_the_room_is_even_asked(wired, monkeypatch):
    """A client can subscribe the instant the door answers, which is before the room has said anything."""
    db_path, _conn = wired
    went, looked = threading.Event(), threading.Event()

    def slow_post(*_a, **_kw):
        went.set()
        # Held open until the test has looked, not for a stretch of wall-clock a loaded
        # machine could outrun; the 60 s only stops a hang.
        looked.wait(timeout=60)
        raise RuntimeError("never mind")

    from core.clients import cell as cell_client

    monkeypatch.setattr(cell_client, "post_turn", slow_post)
    monkeypatch.setattr(relay_mod, "_ASK_AGAIN_S", 0.02)
    os.environ["OPENASSIST_CELL_URL"] = "http://127.0.0.1:1"
    try:
        relay_mod.launch_in_the_room(db_path, _a_turn("t-slow"))
        assert went.wait(timeout=60), "the relay never reached the room"
        assert runbus_mod.is_live("t-slow"), 'a subscriber arriving now would be told this run does not exist'
    finally:
        os.environ.pop("OPENASSIST_CELL_URL", None)
        # The relay's refused post leaves it waiting for the room to write an ending, for as
        # long as the run's cap; no room will, so the row is settled here and the thread ends.
        looked.set()
        with contextlib.closing(migrations.connect(db_path)) as conn:
            runbus_mod.settle_run(conn, "t-slow", "error", "the test is over")


@pytest.mark.parametrize("has_a_room,expected", [(True, "room"), (False, "door")])
def test_the_door_sends_the_turn_where_the_deployment_says(wired, monkeypatch,
                                                           has_a_room, expected):
    """THE DISPATCH ITSELF, driven through `chat.turn`."""
    import core.chat as chat_mod
    from core.clients import cell as cell_client
    from core.agent.loop import relay as relay_module, runbus as runbus_module
    from core.sessions import store as sessions_mod

    db_path, conn = wired
    picked: list[str] = []

    def launched(home):
        """What either launcher answers: a future (`chat.turn` hooks the turn's end on it)."""
        return lambda *a, **k: (picked.append(home), concurrent.futures.Future())[1]

    monkeypatch.setattr(relay_module, "launch_in_the_room", launched("room"))
    monkeypatch.setattr(runbus_module, "launch", launched("door"))
    monkeypatch.setattr(cell_client, "configured", lambda: has_a_room)

    session = sessions_mod.create(conn, title="a turn")
    chat_mod.turn(conn, db_path, session, "hello", picked={},
                  source="api", kind="chat", label="a turn")

    assert picked == [expected], (
        f"a deployment with{'' if has_a_room else 'out'} a room ran the turn in the "
        f"{picked} — the dispatch does not follow the deployment")


def test_a_stream_that_dies_mid_turn_does_not_end_the_turn(wired, monkeypatch):
    """`running` is what the row says for the whole of a turn that is being answered."""
    db_path, conn = wired
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES ('t-mid', 'q', 'work', 'cheap', 'x', 0, 'running')")
    conn.commit()
    monkeypatch.setattr(relay_mod, "_ASK_AGAIN_S", 0.05)
    wrote: list = []

    room = _ARoom([("delta", {"label": "answer", "channel": "text", "block": "b",
                              "text": "par"})], hang_up_after=1)
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            future = relay_mod.launch_in_the_room(
                db_path, _a_turn("t-mid"),
                finish=lambda c, o: wrote.append(o.output) or {})

            # STILL RUNNING: the door must not have ended anything.
            time.sleep(1.0)
            assert not future.done(), 'the door ended a turn the room was still working on'
            assert "done" not in [n for n, _ in _collect("t-mid")], (
                "a terminal frame was published for a turn that had not terminated")

            # Now the room finishes, as it would have anyway.
            finisher = migrations_connect(db_path)
            finisher.execute("UPDATE runs SET status = 'ok', output = 'the real answer' "
                             "WHERE trace_id = 't-mid'")
            finisher.commit()
            finisher.close()
            outcome = future.result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)

    assert outcome.status == "ok" and outcome.output == "the real answer"
    assert wrote == ["the real answer"], "the transcript was written from nothing"


class _ARoomThatDropsTheStream(_ARoom):
    """A room that takes the turn and then loses its stream the way a real one does: HTTP/1.1,
    chunked, one frame, and the socket closed with the body unfinished — which `httpx` reports
    as a protocol error and `stream_turn` as `CellUnavailable`. `_ARoom`'s `hang_up_after`
    cannot show this: its HTTP/1.0 close IS the end of the body, a clean end of stream."""

    def __init__(self, frame: tuple[str, dict]):
        super().__init__([])
        room = self

        class Handler(self.server.RequestHandlerClass):
            protocol_version = "HTTP/1.1"

            def do_POST(self):                                        # noqa: N802
                self.close_connection = True
                super().do_POST()

            def do_GET(self):                                         # noqa: N802
                self.send_response(200)
                self.send_header("Content-Type", "text/event-stream")
                self.send_header("Transfer-Encoding", "chunked")
                self.end_headers()
                chunk = frames_mod.sse(*frame)
                self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n")
                self.wfile.flush()
                room.dropped.set()
                self.close_connection = True               # no closing chunk: a torn body

        self.dropped = threading.Event()
        self.server.RequestHandlerClass = Handler


def test_a_stream_that_drops_after_the_room_took_the_turn_ends_on_the_rooms_answer(
        wired, monkeypatch):
    """The door used to publish `done{error, room_unreachable, "this turn has no answer"}` over a turn the room
    answered."""
    db_path, conn = wired
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES ('t-torn', 'q', 'work', 'cheap', 'x', 0, 'running')")
    conn.commit()
    monkeypatch.setattr(relay_mod, "_ASK_AGAIN_S", 0.05)

    room = _ARoomThatDropsTheStream(("delta", {"label": "answer", "channel": "text",
                                               "block": "b", "text": "par"}))
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            future = relay_mod.launch_in_the_room(db_path, _a_turn("t-torn"))
            assert room.dropped.wait(10), "the room never streamed, so this proves nothing"
            time.sleep(0.3)
            assert not future.done(), "the door ended a turn the room was still answering"
            finisher = migrations_connect(db_path)
            finisher.execute("UPDATE runs SET status = 'ok', output = 'the real answer' "
                             "WHERE trace_id = 't-torn'")
            finisher.commit()
            finisher.close()
            outcome = future.result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)

    assert (outcome.status, outcome.output) == ("ok", "the real answer")
    end = [payload for name, payload in _collect("t-torn") if name == "done"][-1]
    assert end["status"] == "ok" and "reason" not in end, end

    os.environ["OPENASSIST_CELL_URL"] = "http://127.0.0.1:1"
    try:
        relay_mod.launch_in_the_room(db_path, _a_turn("t-refused")).result(timeout=30)
    finally:
        os.environ.pop("OPENASSIST_CELL_URL", None)
    end = [payload for name, payload in _collect("t-refused") if name == "done"][-1]
    assert (end["status"], end["reason"]) == ("error", "room_unreachable"), end


def test_a_room_that_refuses_the_stream_ends_on_the_row_like_one_that_drops_it(monkeypatch):
    """A refused stream (a 4xx on the GET) skipped the settle and left the pause bubble paused: it is read as the stream dropping, and the row decides."""
    import asyncio
    import concurrent.futures

    from core.clients import cell as cell_client

    async def refused(_trace):
        raise cell_client.CellRefused("the room said no", status=403)
        yield                                                               # pragma: no cover  (an async generator)

    reconciled: list[str] = []
    monkeypatch.setattr(cell_client, "stream_turn", refused)
    monkeypatch.setattr(relay_mod, "_reconcile", lambda *a, **k: reconciled.append(a[4]))
    asyncio.run(relay_mod._relay("unused.db", "t-refused-stream", None, concurrent.futures.Future()))
    assert reconciled == [relay_mod.STOPPED_ANSWERING]


def test_the_door_names_the_run_before_it_asks_the_room(wired, monkeypatch):
    """The id in `accepted` is a promise the store has to honour."""
    db_path, conn = wired
    went = threading.Event()

    from core.clients import cell as cell_client

    def slow_post(*_a, **_kw):
        went.set()
        time.sleep(3)
        raise cell_client.CellUnavailable("nobody home")

    monkeypatch.setattr(cell_client, "post_turn", slow_post)
    os.environ["OPENASSIST_CELL_URL"] = "http://127.0.0.1:1"
    try:
        future = relay_mod.launch_in_the_room(db_path, _a_turn("t-named"))
        assert went.wait(timeout=10)
        row = conn.execute("SELECT status FROM runs WHERE trace_id = 't-named'").fetchone()
        assert row is not None, "the room was asked for a turn the store has no record of"
        future.result(timeout=30)
    finally:
        os.environ.pop("OPENASSIST_CELL_URL", None)

    after = conn.execute("SELECT status FROM runs WHERE trace_id = 't-named'").fetchone()
    assert after["status"] == "error", (
        f"a turn the room never took is still {after['status']!r} — it will sit in the "
        f"activity panel as work in flight for ever")


def migrations_connect(db_path):
    from core.db import migrate as migrations

    return migrations.connect(db_path)


def test_a_relayed_ending_closes_the_doors_topic_for_the_sweep(wired):
    """The door's topic is created by the relay and closed by a frame the ROOM produced."""
    db_path, _conn = wired
    room = _ARoom([("done", {"trace_id": "t-gc", "status": "ok", "output": "done"})])
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            relay_mod.launch_in_the_room(db_path, _a_turn("t-gc")).result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)

    assert not runbus_mod.is_live("t-gc"), "the door's topic is still open after the room's turn ended"
    assert runbus_mod.terminal_frame("t-gc") is not None, 'the ring has no ending in it'


def test_a_room_that_answers_badly_is_not_a_room_that_did_nothing(wired, monkeypatch):
    """No route and no listener means the turn never started, and the door closes the row it opened."""
    db_path, conn = wired
    monkeypatch.setattr(relay_mod, "_ASK_AGAIN_S", 0.05)

    from core.clients import cell as cell_client

    def timed_out(*_a, **_kw):
        raise cell_client.CellRefused("the room took too long to answer", status=0)

    monkeypatch.setattr(cell_client, "post_turn", timed_out)
    os.environ["OPENASSIST_CELL_URL"] = "http://127.0.0.1:1"
    try:
        future = relay_mod.launch_in_the_room(db_path, _a_turn("t-slowpost"))
        time.sleep(0.6)
        assert not future.done(), 'the door decided the turn had failed on a refusal the room may have survived'

        finisher = migrations_connect(db_path)
        finisher.execute("UPDATE runs SET status = 'ok', output = 'it ran anyway' "
                         "WHERE trace_id = 't-slowpost'")
        finisher.commit()
        finisher.close()
        outcome = future.result(timeout=30)
    finally:
        os.environ.pop("OPENASSIST_CELL_URL", None)

    assert outcome.status == "ok" and outcome.output == "it ran anyway"


def test_a_relay_thread_that_dies_still_answers_the_caller(wired, monkeypatch):
    """`runbus.launch` wraps its whole worker so a caller can never wait for ever."""
    db_path, _conn = wired

    def explode(*_a, **_kw):
        raise KeyboardInterrupt("something nobody predicted")

    monkeypatch.setattr(relay_mod, "_relay", explode)
    room = _ARoom([("done", {"trace_id": "t-boom", "status": "ok", "output": ""})])
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            future = relay_mod.launch_in_the_room(db_path, _a_turn("t-boom"))
            with pytest.raises(BaseException):
                future.result(timeout=20)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)

    assert future.done(), "the caller would have waited for ever"
    assert [n for n, _ in _collect("t-boom")][-1:] == ["done"], 'the bus was left with no ending'


def test_a_done_error_frame_always_carries_a_sentence(wired, monkeypatch):
    """A leg that died ended on `done{status: "error"}` with only `error` in it."""
    from core.cell import api as cell_api
    from core.agent.loop import resume as resume_mod
    from core.inference.model import ModelUnavailable

    db_path, _conn = wired
    real_relay = relay_mod._relay

    def the_end(trace_id: str) -> dict | None:
        ends = [payload for name, payload in _collect(trace_id) if name == "done"]
        return ends[-1] if ends else None

    def says_why(trace_id: str, reason: str) -> None:
        deadline = time.monotonic() + 20
        while the_end(trace_id) is None and time.monotonic() < deadline:
            time.sleep(0.05)
        end = the_end(trace_id)
        assert end is not None and end["status"] == "error", end
        assert end.get("reason") == reason, end
        assert str(end.get("output") or "").strip(), f"an error ending with no sentence: {end}"

    def dies(*_a, **_kw):
        raise RuntimeError("something nobody predicted")

    with _ARoom([("done", {"trace_id": "t-fine", "status": "ok", "output": "all good"})]) \
            as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            monkeypatch.setattr(relay_mod, "_relay", dies)
            with pytest.raises(BaseException):
                relay_mod.launch_in_the_room(db_path, _a_turn("t-died")).result(timeout=20)
            with pytest.raises(BaseException):
                relay_mod.resume_in_the_room(db_path, "t-gone").result(timeout=20)
            monkeypatch.setattr(relay_mod, "_relay", real_relay)
            fine = relay_mod.launch_in_the_room(db_path, _a_turn("t-fine")).result(timeout=20)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)
    os.environ["OPENASSIST_CELL_URL"] = "http://127.0.0.1:1"
    try:
        relay_mod.launch_in_the_room(db_path, _a_turn("t-never-taken")).result(timeout=30)
    finally:
        os.environ.pop("OPENASSIST_CELL_URL", None)
    says_why("t-died", "crash")
    says_why("t-gone", "crash")
    says_why("t-never-taken", "room_unreachable")
    assert fine.status == "ok" and "reason" not in (the_end("t-fine") or {"reason": "none"})

    for trace, raised, reason in (("t-no-model", ModelUnavailable("no local model"),
                                   "model_unavailable"),
                                  ("t-broke", RuntimeError("a bug"), "crash")):
        async def resume_run(*_a, _raised=raised, **_kw):
            raise _raised

        monkeypatch.setattr(resume_mod, "resume_run", resume_run)
        cell_api._resume_detached(trace, here=False)
        says_why(trace, reason)


def test_a_room_resume_that_dies_settles_the_run_it_claimed_and_leaves_a_pause_standing(
        wired, monkeypatch):
    """The room's resume thread published `done{error}` when `resume_run` raised, and left the row as it found it."""
    import sqlite3

    from core.cell import api as cell_api
    from core.agent.loop import resume as resume_mod

    db_path, conn = wired
    for trace, status in (("t-claimed", "needs_approval"), ("t-unclaimed", "needs_approval")):
        conn.execute(
            "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, output) "
            "VALUES (?, 'q', 'work', 'cheap', 'x', 0, ?, 'waiting for your approval')",
            (trace, status))
    conn.commit()

    async def claims_then_dies(leg_conn, trace_id, **_):
        leg_conn.execute("UPDATE runs SET status = 'running' WHERE trace_id = ?", (trace_id,))
        leg_conn.commit()
        raise RuntimeError("the route could not be rebuilt")

    async def dies_before_the_claim(_leg_conn, _trace_id, **_):
        raise sqlite3.OperationalError("database is locked")

    def the_end(trace_id: str) -> dict:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            ends = [payload for name, payload in _collect(trace_id) if name == "done"]
            if ends:
                return ends[-1]
            time.sleep(0.05)
        raise AssertionError(f"no ending was published for {trace_id}")

    monkeypatch.setattr(resume_mod, "resume_run", claims_then_dies)
    cell_api._resume_detached("t-claimed", here=False)
    claimed = the_end("t-claimed")
    monkeypatch.setattr(resume_mod, "resume_run", dies_before_the_claim)
    cell_api._resume_detached("t-unclaimed", here=False)
    unclaimed = the_end("t-unclaimed")

    row = conn.execute("SELECT status, output FROM runs WHERE trace_id = 't-claimed'").fetchone()
    assert (claimed["status"], claimed["reason"], claimed["resumed"]) == ("error", "crash", True)
    assert (row["status"], row["output"]) == ("error", claimed["output"]), (
        "the ending and the row it is about say two different things")
    assert "the route could not be rebuilt" in claimed["output"]

    row = conn.execute("SELECT status, output FROM runs WHERE trace_id = 't-unclaimed'"
                       ).fetchone()
    assert (unclaimed["status"], unclaimed["resumed"]) == ("needs_approval", False)
    assert "reason" not in unclaimed and "still waiting" in unclaimed["output"]
    assert (row["status"], row["output"]) == ("needs_approval", "waiting for your approval")


def test_a_resume_runs_in_the_room_and_its_frames_come_back(wired):
    """The second leg goes where the first did."""
    db_path, _conn = wired
    # The boundary first, as a real room's ring always carries it: `reopen` publishes
    # `resumed` before the second leg produces anything.
    room = _ARoom([("resumed", {"trace_id": "t-res"}), ("live", {}),
                   ("span", {"trace_id": "t-res", "label": "step"}),
                   ("done", {"trace_id": "t-res", "status": "ok",
                             "output": "carried on", "resumed": True})])
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            outcome = relay_mod.resume_in_the_room(db_path, "t-res").result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)

    assert outcome.status == "ok" and outcome.output == "carried on"
    names = [n for n, _ in _collect("t-res")]
    assert "span" in names and names[-1] == "done", names
    assert room.posted and room.posted[-1]["trace_id"] == "t-res"


def test_the_doors_reopen_publishes_the_decision_the_tab_will_read(wired):
    """THE DOOR'S OWN REOPEN, the one a browser tab actually subscribes to."""
    from core.security.approvals import decide
    from core.types import now_ms

    db_path, conn = wired
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES ('t-res-decided', 's1', 'work', 'Write', 'irreversible-needs-approval', "
        "'because', ?)", (now_ms(),))
    conn.commit()
    approval_id = conn.execute("SELECT id FROM approvals").fetchone()["id"]
    assert decide(conn, approval_id, "approved", by="owner", via="single", scope="once")

    room = _ARoom([("resumed", {"trace_id": "t-res-decided"}), ("live", {}),
                   ("done", {"trace_id": "t-res-decided", "status": "ok",
                             "output": "carried on", "resumed": True})])
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            future = relay_mod.resume_in_the_room(db_path, "t-res-decided")
            # PUBLISHED SYNCHRONOUSLY, before the background thread even starts — the
            # whole reason this call opens its own connection ahead of the room's answer.
            resumed = dict(_collect("t-res-decided"))["resumed"]
            outcome = future.result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)

    assert outcome.status == "ok"
    assert resumed["approval_id"] == approval_id
    assert resumed["decision"] == "approved"
    assert resumed["decided_by"] == "owner"
    assert resumed["decided_via"] == "single"
    assert resumed["scope"] == "once"
    assert "decided_at" in resumed


def test_an_unreachable_room_raises_rather_than_settling(wired):
    """The narrow property: no room, no resume."""
    db_path, _conn = wired
    os.environ["OPENASSIST_CELL_URL"] = "http://127.0.0.1:1"
    try:
        future = relay_mod.resume_in_the_room(db_path, "t-down")
        with pytest.raises(Exception) as refusal:
            future.result(timeout=30)
    finally:
        os.environ.pop("OPENASSIST_CELL_URL", None)

    assert "not answering" in str(refusal.value)


def test_a_resume_reads_its_own_leg_and_not_the_pause_it_answered(wired):
    """The room's stream replays the whole ring before it goes live."""
    db_path, _conn = wired
    wrote: list = []
    room = _ARoom([
        # The first leg, replayed: this is what a paused run's ring holds.
        ("routed", {"trace_id": "t-two", "adapter": "local"}),
        ("done", {"trace_id": "t-two", "status": "needs_approval",
                  "output": "Paused: approve the send to continue."}),
        # The boundary, and then the leg the door asked for.
        ("resumed", {"trace_id": "t-two"}),
        ("live", {}),
        ("span", {"trace_id": "t-two", "label": "sending"}),
        ("done", {"trace_id": "t-two", "status": "ok", "output": "sent it",
                  "resumed": True}),
    ])
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            outcome = relay_mod.resume_in_the_room(
                db_path, "t-two",
                finish=lambda c, o: wrote.append(o.output) or {}).result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)

    assert outcome.status == "ok" and outcome.output == "sent it", 'the resume settled on the pause it was answering'
    assert wrote == ["sent it"]
    names = [n for n, _ in _collect("t-two")]
    assert names.count("done") == 1, f"the pause was republished as an ending: {names}"
    assert "routed" not in names, "the first leg's frames were replayed onto the door's bus"


def test_a_room_resume_a_stop_beat_to_its_claim_reaches_the_door_as_stopped_underneath(wired):
    """The door records nothing for it: the stop's own bubble settles the thread (`record_outcome`)."""
    db_path, _conn = wired
    got: list = []
    room = _ARoom([
        ("resumed", {"trace_id": "t-stop"}),
        ("live", {}),
        ("done", {"trace_id": "t-stop", "status": "error", "output": "cannot resume t-stop: the run was stopped while this resume was starting",
                  "events": 0, "approvals": [], "resumed": True, "stopped_underneath": True}),
    ])
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            outcome = relay_mod.resume_in_the_room(db_path, "t-stop", finish=lambda c, o: got.append(o) or {}).result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)

    assert outcome.stopped_underneath is True and outcome.superseded_underneath is False
    assert [o.stopped_underneath for o in got] == [True]


def test_a_second_resume_reads_its_own_leg_and_not_the_one_before_it(wired):
    """THE FIRST FIX WAS HALF A FIX, and the verify caught it."""
    db_path, _conn = wired
    room = _ARoom([
        ("routed", {"trace_id": "t-3", "adapter": "local"}),
        ("done", {"trace_id": "t-3", "status": "needs_approval", "output": "pause one"}),
        ("resumed", {"trace_id": "t-3"}),
        ("span", {"trace_id": "t-3", "label": "leg two"}),
        ("done", {"trace_id": "t-3", "status": "needs_approval", "output": "pause two"}),
        ("resumed", {"trace_id": "t-3"}),
        ("live", {}),
        ("done", {"trace_id": "t-3", "status": "ok", "output": "the real answer"}),
    ])
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            outcome = relay_mod.resume_in_the_room(db_path, "t-3").result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)

    assert outcome.output == "the real answer", "the second resume settled on an earlier leg's pause"
    names = [n for n, _ in _collect("t-3")]
    assert names.count("done") == 1, f"an earlier ending was republished: {names}"


def test_a_replay_with_no_boundary_is_treated_as_history_not_as_this_leg(wired):
    """The ring rolls."""
    db_path, conn = wired
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, output) "
        "VALUES ('t-rolled', 'q', 'work', 'cheap', 'x', 0, 'ok', 'from the row')")
    conn.commit()
    room = _ARoom([
        ("lost", {"frames": 12, "reason": "the replay ring rolled"}),
        ("done", {"trace_id": "t-rolled", "status": "needs_approval", "output": "a pause"}),
        ("live", {}),
    ])
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            outcome = relay_mod.resume_in_the_room(db_path, "t-rolled").result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)

    assert outcome.output == "from the row", f'a trimmed replay was read as this leg: {outcome.output!r}'


def test_a_resume_the_room_never_took_does_not_leave_the_topic_live_for_ever(wired):
    """`reopen` clears `finished_ms` BEFORE the room is asked."""
    db_path, _conn = wired
    os.environ["OPENASSIST_CELL_URL"] = "http://127.0.0.1:1"
    try:
        with pytest.raises(Exception):
            relay_mod.resume_in_the_room(db_path, "t-stuck").result(timeout=30)
    finally:
        os.environ.pop("OPENASSIST_CELL_URL", None)

    assert not runbus_mod.is_live("t-stuck"), 'the topic was reopened and never closed'
    assert [n for n, _ in _collect("t-stuck")][-1] in runbus_mod.TERMINAL, 'the topic closed without a terminal frame'


def test_a_resume_puts_the_door_s_watchers_back_on_the_live_queue(wired):
    """A pause sets `finished_ms` on the door's topic."""
    db_path, _conn = wired
    runbus_mod.register("t-live")
    runbus_mod.publish("t-live", "done", {"trace_id": "t-live",
                                          "status": "needs_approval"})
    assert not runbus_mod.is_live("t-live"), "the pause did not close the topic"

    room = _ARoom([("resumed", {"trace_id": "t-live"}), ("live", {}),
                   ("done", {"trace_id": "t-live", "status": "ok", "output": "on"})])
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            relay_mod.resume_in_the_room(db_path, "t-live").result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)

    frames = [n for n, _ in _collect("t-live")]
    assert "resumed" in frames, "the door's own bus never heard the run reopen"


def test_the_room_is_told_when_the_owner_refused_to_send(wired):
    """`here` means the owner declined to let this content leave the machine."""
    db_path, _conn = wired
    room = _ARoom([("resumed", {"trace_id": "t-here"}), ("live", {}),
                   ("done", {"trace_id": "t-here", "status": "ok", "output": ""})])
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            relay_mod.resume_in_the_room(db_path, "t-here", here=True).result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)

    assert room.posted[-1]["here"] is True, f'the room was not told the send was refused: {room.posted[-1]}'


def test_the_dispatch_sends_a_resume_where_the_deployment_says(wired, monkeypatch):
    """One dispatch for every resume — the approval tap, the bulk tap."""
    import asyncio

    from core.clients import cell as cell_client
    from core.agent.loop import relay as relay_module, resume as resume_module

    db_path, conn = wired
    picked: list[str] = []
    monkeypatch.setattr(relay_module, "resume_in_the_room",
                        lambda *a, **k: picked.append("room") or _settled())

    async def here(*_a, **_k):
        picked.append("door")

    monkeypatch.setattr(resume_module, "resume_run", here)

    monkeypatch.setattr(cell_client, "configured", lambda: True)
    asyncio.run(relay_module.resume_anywhere(conn, "t-x"))
    monkeypatch.setattr(cell_client, "configured", lambda: False)
    asyncio.run(relay_module.resume_anywhere(conn, "t-x"))

    assert picked == ["room", "door"], picked


def _settled():
    import concurrent.futures

    done: concurrent.futures.Future = concurrent.futures.Future()
    done.set_result(None)
    return done


def test_a_decision_survives_a_room_that_is_not_there(tmp_path, monkeypatch):
    """THE INVARIANT THIS ITEM IS ABOUT, driven through the route rather than beside it."""
    from fastapi.testclient import TestClient

    from core.api import create_app
    from core.types import now_ms

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "the-doors-bearer")
    monkeypatch.setenv("OPENASSIST_CELL_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("OPENASSIST_CELL_TOKEN", "shared")

    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, "
                 "status) VALUES ('t-tap', 'q', 'work', 'cheap', 'x', 1, "
                 "'needs_approval')")
    conn.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, "
                 "requested_at) VALUES ('t-tap', 's1', 'work', 'Write', 'r', 'why', ?)",
                 (now_ms(),))
    conn.commit()
    # A RESUMABLE RUN, or the route answers "moot" and never reaches the dispatch at all — a run with nothing
    # to continue is a different case from a room that cannot be reached, and only the second one is what this
    # test is about.
    from core.agent.loop import replay as replay_mod

    replay_mod.checkpoint(conn, "t-tap", "pending_approval",
                          {"tool": "Write", "args": {}, "span_id": "s1"})
    replay_mod.checkpoint(conn, "t-tap", "messages",
                          [{"role": "user", "content": "q"}])
    conn.commit()
    approval_id = conn.execute("SELECT id FROM approvals").fetchone()["id"]

    client = TestClient(create_app(db_path))
    answer = client.post(f"/api/v1/approvals/{approval_id}/decide", json={"content_sha256": shown(client, approval_id), "approve": True},
                         headers={"Authorization": "Bearer the-doors-bearer"})

    assert answer.status_code < 500, f'the owner got a {answer.status_code} for a room being down: {answer.text[:200]}'
    body = answer.json()
    assert body.get("resumed") is not True, body
    assert "paused" in json.dumps(body), f'the answer does not say the run is still paused: {body}'

    row = conn.execute("SELECT decided_at FROM approvals WHERE id = ?",
                       (approval_id,)).fetchone()
    assert row["decided_at"] is not None, 'the decision was rolled back because the room could not be reached'
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 't-tap'"
                        ).fetchone()["status"] == "needs_approval", (
        "the run stopped being paused without being resumed")
    conn.close()


def _a_paused_write(tmp_path, monkeypatch):
    """A run paused on one write card with a resumable conversation, and an owner's console whose room cannot be reached."""
    from fastapi.testclient import TestClient

    from core.api import create_app
    from core.agent.loop import replay as replay_mod
    from core.types import now_ms

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "the-doors-bearer")
    monkeypatch.setenv("OPENASSIST_CELL_URL", "http://127.0.0.1:1")
    monkeypatch.setenv("OPENASSIST_CELL_TOKEN", "shared")
    conn = fresh_db(tmp_path / "openassist.db")
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES ('t-tap', 'q', 'work', 'cheap', 'x', 1, 'needs_approval')")
    conn.execute("INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) VALUES ('t-tap', 's1', 'work', 'Write', 'r', 'why', ?)", (now_ms(),))
    conn.commit()
    replay_mod.checkpoint(conn, "t-tap", "pending_approval", {"tool": "Write", "args": {}, "span_id": "s1"})
    replay_mod.checkpoint(conn, "t-tap", "messages", [{"role": "user", "content": "q"}])
    conn.commit()
    approval_id = conn.execute("SELECT id FROM approvals").fetchone()["id"]
    client = TestClient(create_app(tmp_path / "openassist.db"))
    return conn, client, approval_id


def test_a_deny_the_room_could_not_carry_on_says_the_run_is_still_paused_and_can_be_tapped_again(tmp_path, monkeypatch):
    """A Deny is recorded and its run could not be carried on because the process that runs turns is down."""
    from core.agent.loop import relay as relay

    conn, client, approval_id = _a_paused_write(tmp_path, monkeypatch)
    bearer = {"Authorization": "Bearer the-doors-bearer"}
    body = {"decision": "deny", "content_sha256": shown(client, approval_id)}

    first = client.post(f"/api/v1/approvals/{approval_id}/decide", json=body, headers=bearer)
    assert first.status_code == 200, first.text
    said = first.json()
    assert said["ok"] is False and said["status"] == "failed" and said["resumed"] is False, said
    assert "Your Deny is recorded" in said["output"] and "will not run" in said["output"] and "still paused" in said["output"], said
    assert "Tap Deny again" in said["output"] and "send a message" in said["output"], said
    assert conn.execute("SELECT decision FROM approvals WHERE id = ?", (approval_id,)).fetchone()["decision"] == "denied"
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 't-tap'").fetchone()["status"] == "needs_approval"

    # STILL DOWN: the second Deny is answered the same way, not as a conflict that leaves the owner nowhere.
    again = client.post(f"/api/v1/approvals/{approval_id}/decide", json=body, headers=bearer)
    assert again.status_code == 200 and again.json()["ok"] is False and "Your Deny is recorded" in again.json()["output"], again.text

    # BACK: the same tap carries the run on, as a first Deny that had found the process up would have.
    started: list[str] = []

    async def taken(db_path, trace_id, **_k):
        started.append(trace_id)

    monkeypatch.setattr(relay, "resume_taken", taken)
    carried = client.post(f"/api/v1/approvals/{approval_id}/decide", json=body, headers=bearer)
    assert carried.status_code == 200, carried.text
    assert carried.json()["resumed"] is True and carried.json()["decision"] == "denied", carried.json()
    assert started == ["t-tap"]
    conn.close()


def test_only_a_deny_is_tried_again_and_only_for_a_run_still_paused_on_the_skipped_call(tmp_path, monkeypatch):
    """The second tap never turns into an approval or into a resume of a run that is not waiting on the skipped call: an Allow on a decided card is
    still "not pending", and so is a Deny once the run has moved past it."""
    from core.agent.loop import replay as replay_mod

    conn, client, approval_id = _a_paused_write(tmp_path, monkeypatch)
    bearer = {"Authorization": "Bearer the-doors-bearer"}
    sha = shown(client, approval_id)
    client.post(f"/api/v1/approvals/{approval_id}/decide", json={"decision": "deny", "content_sha256": sha}, headers=bearer)

    allow = client.post(f"/api/v1/approvals/{approval_id}/decide", json={"decision": "approve", "scope": "once", "content_sha256": sha}, headers=bearer)
    assert allow.status_code == 409, allow.text

    held = replay_mod.last_checkpoint(conn, "t-tap", "pending_approval")
    replay_mod.checkpoint(conn, "t-tap", "pending_approval", {**held, "done": True})
    conn.commit()
    past = client.post(f"/api/v1/approvals/{approval_id}/decide", json={"decision": "deny", "content_sha256": sha}, headers=bearer)
    assert past.status_code == 409, past.text
    assert conn.execute("SELECT decision FROM approvals WHERE id = ?", (approval_id,)).fetchone()["decision"] == "denied"
    conn.close()


def test_a_turn_whose_mint_is_refused_never_reaches_the_room_and_settles_its_row(
        wired, monkeypatch):
    """The console holds the standing bearer."""
    from core.security import turn as turn_mod

    db_path, conn = wired
    posted = []
    monkeypatch.setattr(relay_mod.cell_client, "post_turn",
                        lambda *a, **k: posted.append(k.get("capability")))
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", "t")
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {"error": "the policy would not allow it"})
    outcome = relay_mod.launch_in_the_room(db_path, _a_turn("t-nomint")).result(timeout=30)
    assert outcome.status == "error" and "did not mint a capability" in outcome.output
    assert posted == []
    assert conn.execute("SELECT status FROM runs WHERE trace_id = 't-nomint'").fetchone()[0] \
        == "error"

    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {})  # no answer at all: the sentinel is not there, which is not a refusal
    outcome = relay_mod.launch_in_the_room(db_path, _a_turn("t-nosentinel")).result(timeout=30)
    assert outcome.status == "error" and "could not be reached" in outcome.output and "did not mint" not in outcome.output
    assert posted == []

    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {"capability": "cap-ok"})
    monkeypatch.setattr(relay_mod, "_relay", _resolved_relay)
    relay_mod.launch_in_the_room(db_path, _a_turn("t-minted")).result(timeout=30)
    assert posted == ["cap-ok"]


async def _resolved_relay(db_path, trace_id, finish, future, **kw):
    future.set_result(None)


def test_a_host_launch_whose_mint_is_refused_settles_its_row_and_closes_its_topic(
        wired, monkeypatch):
    """`runbus.launch` opens the row and the topic before it mints."""
    from core.security import turn as turn_mod

    db_path, conn = wired
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", "t")
    monkeypatch.setattr(turn_mod, "_post", lambda *a, **k: {})
    future = runbus_mod.launch(db_path, _a_turn("t-host-nomint"))
    with pytest.raises(turn_mod.LaunchRefused, match="standing bearer"):
        future.result(timeout=30)
    row = conn.execute("SELECT status, output FROM runs WHERE trace_id = 't-host-nomint'"
                       ).fetchone()
    assert row[0] == "error" and "standing bearer" in (row[1] or "")
    assert not runbus_mod.is_live("t-host-nomint")
    assert [n for n, _ in _collect("t-host-nomint")][-1] in runbus_mod.TERMINAL


def test_the_doors_own_refused_mint_ends_refused_not_room_unreachable(wired):
    """A room that was never asked because the console could not mint a capability for the turn did not fail to
    answer: the turn was refused."""
    import concurrent.futures

    from core.security.turn import MintRefused, MintUnavailable

    db_path, conn = wired
    for trace, exc, reason, said in (("t-mint", MintRefused("nothing minted"), "refused", "did not mint a capability"),
                                     ("t-sentinel-down", MintUnavailable("nothing listening"), "room_unreachable", "could not be reached"),
                                     ("t-down", OSError("no route"), "room_unreachable", "did not take this turn")):
        runbus_mod.register(trace)
        runbus_mod.queue_run(conn, _a_turn(trace), trace)
        relay_mod._the_room_never_took_it(db_path, trace, exc, concurrent.futures.Future())
        end = [p for name, p in _collect(trace) if name == "done"][-1]
        assert (end["status"], end["reason"]) == ("error", reason), end
        assert said in end["output"], end


def test_a_reopen_after_eviction_continues_the_step_count(wired):
    """The TTL collected the topic; the ledger still says forty tool calls were made."""
    db_path, conn = wired
    for i in range(40):
        conn.execute("INSERT INTO events (trace_id, span_id, ts, kind) "
                     "VALUES ('t-evicted', ?, 1, 'tool_call')", (f"s{i}",))
    conn.commit()
    runbus_mod._TOPICS.pop("t-evicted", None)
    os.environ["OPENASSIST_CELL_URL"] = "http://127.0.0.1:1"
    try:
        with pytest.raises(Exception):
            relay_mod.resume_in_the_room(db_path, "t-evicted").result(timeout=30)
    finally:
        os.environ.pop("OPENASSIST_CELL_URL", None)
    assert runbus_mod._TOPICS["t-evicted"].steps == 40
    runbus_mod.publish("t-evicted", "span", {"trace_id": "t-evicted", "kind": "tool_call"})
    assert dict(_collect("t-evicted"))["span"]["step"] == 41


def test_a_first_leg_holds_its_run_until_its_capability_is_ended(wired, monkeypatch):
    """A card tapped while the first leg's relay was still closing started the resume, and that relay's `end_turn` (keyed
    by the trace) then ended the resumed leg's fresh bearer: its next model call was a 401. The first leg holds the run as a resume does
    (`relay.leg_in_flight`), so a tap in that window is early and decides nothing (`approvals._going`)."""
    db_path, _conn = wired
    ended: list[bool] = []
    monkeypatch.setattr(relay_mod.turn_mod, "begin_turn", lambda trace_id, **_k: "cap-first-leg")
    monkeypatch.setattr(relay_mod.turn_mod, "end_turn", lambda trace_id, **_k: ended.append(relay_mod.leg_in_flight(trace_id)))
    room = _ARoom([("done", {"trace_id": "t-1", "status": "needs_approval", "output": "paused"})])
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            relay_mod.launch_in_the_room(db_path, _a_turn(), kind="chat").result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)
    deadline = time.monotonic() + 10
    while relay_mod.leg_in_flight("t-1") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert ended == [True], "the first leg let go of its run before its capability was ended"
    assert not relay_mod.leg_in_flight("t-1"), "the first leg never let go of its run"


def test_a_first_leg_lets_go_of_its_run_even_when_ending_its_capability_raises(wired, monkeypatch):
    """`end_turn` is meant never to raise; if it does, the claim is still released, or every later tap on the run is refused."""
    db_path, _conn = wired
    monkeypatch.setattr(relay_mod.turn_mod, "begin_turn", lambda trace_id, **_k: "cap-first-leg")
    monkeypatch.setattr(relay_mod.turn_mod, "end_turn", lambda trace_id, **_k: (_ for _ in ()).throw(RuntimeError("the sentinel went away")))
    room = _ARoom([("done", {"trace_id": "t-1", "status": "needs_approval", "output": "paused"})])
    with room as url:
        os.environ["OPENASSIST_CELL_URL"] = url
        try:
            relay_mod.launch_in_the_room(db_path, _a_turn(), kind="chat").result(timeout=30)
        finally:
            os.environ.pop("OPENASSIST_CELL_URL", None)
    deadline = time.monotonic() + 10
    while relay_mod.leg_in_flight("t-1") and time.monotonic() < deadline:
        time.sleep(0.05)
    assert not relay_mod.leg_in_flight("t-1"), "a raising end_turn kept the run claimed"
