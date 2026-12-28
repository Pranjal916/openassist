"""The room's door, driven as a real process."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

import pytest

from core.agent.loop.outcome import RunRequest
from core.types import Caps
from core.agent.loop.bootstrap import SCHEDULER_LOOP

pytestmark = pytest.mark.slow

REPO = Path(__file__).resolve().parents[2]

TOKEN = "cell-token-for-the-suite-not-a-real-secret"
START_WITHIN_S = 180.0


def _free_port() -> int:
    """A port nobody is on, so this never reaches a running room."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


def _call(url: str, *, bearer: str | None = None, body: dict | None = None,
          timeout: float = 10.0) -> tuple[int, str]:
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Content-Type": "application/json"}
    if bearer is not None:
        headers["Authorization"] = f"Bearer {bearer}"
    call = urllib.request.Request(url, data=data, headers=headers,
                                  method="POST" if data else "GET")
    try:
        with urllib.request.urlopen(call, timeout=timeout) as answer:
            return answer.status, answer.read().decode()
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace")


def _a_room(tmp_path, monkeypatch, capsys, token: str | None):
    """`openassist cell` on a free port, against a database of its own, reaching nothing."""
    from core.cli import entry

    data = tmp_path / "data"
    data.mkdir()
    for key, value in {"OPENASSIST_DATA_DIR": str(data),
                       "OPENASSIST_DB": str(data / "openassist.db"),
                       "OPENASSIST_BRAINS_DIR": str(data / "brains"),
                       "OPENASSIST_HOSTD_URL": "http://127.0.0.1:1",
                       "OPENASSIST_HOST_ADAPTER_URL": "http://127.0.0.1:1",
                       "OPENASSIST_CELL_PORT": str(_free_port())}.items():
        monkeypatch.setenv(key, value)
    monkeypatch.delenv("OPENASSIST_CELL_TOKEN", raising=False)
    if token is not None:
        monkeypatch.setenv("OPENASSIST_CELL_TOKEN", token)
    env = dict(os.environ)

    # Setup only: the migration's exit code and output matter, not that it is a process.
    assert entry.main(["migrate"]) == 0, capsys.readouterr().err

    room = subprocess.Popen([sys.executable, "-m", "core.cli", "cell"],
                            cwd=str(REPO), env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    url = f"http://127.0.0.1:{env['OPENASSIST_CELL_PORT']}"
    # A deadline, not a stopwatch: the room is up when /healthz answers, and on a loaded CI box its imports alone took over 30 s.
    deadline = time.monotonic() + START_WITHIN_S
    while time.monotonic() < deadline:
        if room.poll() is not None:
            raise AssertionError(f"the room exited: {room.stdout.read()}")
        try:
            with urllib.request.urlopen(f"{url}/healthz", timeout=1) as answer:
                if answer.status == 200:
                    break
        except (urllib.error.URLError, OSError):
            time.sleep(0.05)
    else:
        room.terminate()
        raise AssertionError("the room never answered /healthz")
    try:
        yield url
    finally:
        room.terminate()
        room.wait(timeout=15)


@pytest.fixture()
def a_running_room(tmp_path, monkeypatch, capsys):
    yield from _a_room(tmp_path, monkeypatch, capsys, TOKEN)


@pytest.fixture()
def a_room_with_no_bearer(tmp_path, monkeypatch, capsys):
    """A room whose deployment forgot to hand it the shared secret."""
    yield from _a_room(tmp_path, monkeypatch, capsys, None)


def test_the_room_refuses_a_turn_without_the_shared_bearer(a_running_room):
    """The room runs untrusted work and holds no bearer that decides anything."""
    body = {"request": RunRequest(text="hello").to_dict()}

    assert _call(f"{a_running_room}/turn", body=body)[0] == 401
    assert _call(f"{a_running_room}/turn", bearer="not-the-one", body=body)[0] == 401


def test_the_room_accepts_a_turn_with_it_and_actually_starts_one(a_running_room):
    """Accepted, not finished: the id comes back before the work does."""
    body = {"request": RunRequest(text="hello", trace_id="a-known-trace",
                                  dry_run=True, memory=False).to_dict()}
    code, said = _call(f"{a_running_room}/turn", bearer=TOKEN, body=body)

    assert code == 200, said
    answer = json.loads(said)
    assert answer["accepted"] is True
    assert answer["trace_id"] == "a-known-trace", 'the room renamed a run the door had already told a client about'

    call = urllib.request.Request(f"{a_running_room}/turn/a-known-trace/stream",
                                  headers={"Authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(call, timeout=30) as stream:
        body = stream.read(4000).decode()
    assert "from_store" not in body, 'the room answered from the durable row, so no run was ever launched'


def test_the_stream_needs_the_bearer_too_and_opens_with_accepted(a_running_room):
    """A stream is a read of everything a turn said, so it is guarded like the write."""
    assert _call(f"{a_running_room}/turn/whatever/stream")[0] == 401

    call = urllib.request.Request(f"{a_running_room}/turn/unknown-trace/stream",
                                  headers={"Authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(call, timeout=10) as answer:
        assert answer.status == 200
        first = answer.readline().decode()
        assert first.strip() == "event: accepted", first
        rest = answer.read(600).decode()

    # A stream that closes on a frame the door does not treat as an ending leaves the door's future unresolved
    # and its tab spinning; `done` from the durable row is what `core/api/v1/runs.py` sends for the same case.
    assert "event: done" in rest, rest
    assert '"status": "unknown"' in rest, rest


def test_a_request_survives_the_crossing_with_its_types():
    """A turn crosses a process boundary now."""
    # EVERY FIELD OFF ITS DEFAULT, or the assertion is vacuous for the ones left alone: `from_dict` re-
    # supplies a default the wire never carried, so a dropped field round-trips equal.
    original = RunRequest(
        text="what did I say?", ns="work", tier="hard", caps=Caps(max_tokens=99),
        memory=False, memory_k=3, dry_run=True, verbose=True,
        allow_cloud=False,
        provider=("anthropic", "claude-sonnet-5"),
        trace_id="t-1", job="nightly", interactive=True, unattended=True, spoken=True,
        history=({"role": "user", "content": "hello"},),
        history_of="conv-1", workdir_key="conv-1", source="chat")

    back = RunRequest.from_dict(json.loads(json.dumps(original.to_dict())))

    assert back == original
    assert isinstance(back.provider, tuple) and isinstance(back.history, tuple)
    assert isinstance(back.caps, Caps)


def test_a_field_the_far_side_does_not_know_is_refused_not_dropped():
    """Both sides are the same build, so an unknown key is version skew."""
    with pytest.raises(ValueError, match="unknown request fields"):
        RunRequest.from_dict({"text": "hi", "spend_freely": True})


def test_a_room_handed_no_bearer_refuses_everyone_rather_than_everything(
        a_room_with_no_bearer):
    """`hmac.compare_digest("", "")` IS TRUE."""
    body = {"request": RunRequest(text="hello").to_dict()}

    assert _call(f"{a_room_with_no_bearer}/turn", body=body)[0] == 401
    assert _call(f"{a_room_with_no_bearer}/turn", bearer="", body=body)[0] == 401
    assert _call(f"{a_room_with_no_bearer}/turn", bearer=TOKEN, body=body)[0] == 401
    # And it is still up: refusing work is not the same as failing to start.
    with urllib.request.urlopen(f"{a_room_with_no_bearer}/healthz", timeout=5) as answer:
        assert answer.status == 200


def test_every_route_the_room_serves_needs_the_bearer(a_running_room):
    """The census the router-level dependency makes possible."""
    from core.cell.app import create_app

    served = {(method, path)
              for path, methods in create_app().openapi()["paths"].items()
              for method in methods}
    assert served, "the room serves nothing, so this census proves nothing"

    for method, path in sorted(served):
        asked = path.replace("{trace_id}", "some-trace")
        call = urllib.request.Request(f"{a_running_room}{asked}",
                                      data=b"{}" if method == "post" else None,
                                      headers={"Content-Type": "application/json"},
                                      method=method.upper())
        try:
            with urllib.request.urlopen(call, timeout=10) as answer:
                code = answer.status
        except urllib.error.HTTPError as exc:
            code = exc.code
        if path == "/healthz":
            assert code == 200, f"the healthcheck needs a bearer: {code}"
        else:
            assert code == 401, f'{method.upper()} {path} answered {code} to a caller with no bearer'


def test_the_streams_parser_reads_what_the_room_writes():
    """The two halves of the wire checked against each other rather than by eye."""
    import asyncio

    from core.clients import cell as cell_client
    from core.agent.loop import frames as frames_mod

    written = (frames_mod.sse("delta", {"text": "hel"})
               # NO SPACE AFTER THE COLON is legal SSE and what a proxy may hand on, so
               # the reader has to take it — our own encoder writes the space, which is
               # why feeding it only our own bytes proves nothing about this.
               + b'event:delta\ndata:{"text": "lo"}\n\n'
               + b"event: broken\ndata: {not json\n\n"
               + frames_mod.sse("done", {"status": "ok"}))

    async def lines():
        for line in written.decode().split("\n"):
            yield line

    async def read():
        return [frame async for frame in cell_client._events(lines())]

    assert asyncio.run(read()) == [
        ("delta", {"text": "hel"}), ("delta", {"text": "lo"}), ("done", {"status": "ok"})]


def test_the_room_refuses_a_resume_with_no_trace(a_running_room):
    """A resume names a run."""
    code, said = _call(f"{a_running_room}/resume", bearer=TOKEN, body={})
    assert code == 400, said
    assert "trace_id" in said


def test_a_resume_the_room_cannot_do_is_refused_rather_than_accepted(a_running_room):
    """`resume_run` returns early for a trace with nothing to continue, before it publishes anything."""
    code, said = _call(f"{a_running_room}/resume", bearer=TOKEN,
                       body={"trace_id": "t-nothing-to-resume"})

    assert code == 409, f"the room answered {code}: {said[:160]}"
    assert said.strip(), "the refusal says nothing about why"


def test_a_resume_the_room_accepts_reopens_the_trace_on_its_bus(a_running_room, tmp_path):
    """The evidence a second leg really started: the room reopens the topic."""
    import sqlite3

    # A run the room can ACTUALLY resume: paused, with a conversation to continue. Written
    # straight into the shared database, which is what the door does before it taps.
    db = sqlite3.connect(tmp_path / "data" / "openassist.db")
    db.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
               "VALUES ('t-paused', 'q', 'work', 'cheap', 'x', 1, 'needs_approval')")
    db.execute("INSERT INTO checkpoints (trace_id, seq, kind, payload, ts) VALUES "
               "('t-paused', 1, 'messages', ?, 1)",
               (json.dumps([{"role": "user", "content": "q"}]),))
    db.commit()
    db.close()

    code, said = _call(f"{a_running_room}/resume", bearer=TOKEN,
                       body={"trace_id": "t-paused"})
    assert code == 200, f"the room refused a run it can continue: {code} {said[:200]}"

    # AND THE BUS HEARD IT. `_resume_detached` reopens before its thread starts, so a
    # door streaming immediately finds a live topic rather than replaying the pause.
    call = urllib.request.Request(f"{a_running_room}/turn/t-paused/stream",
                                  headers={"Authorization": f"Bearer {TOKEN}"})
    with urllib.request.urlopen(call, timeout=30) as stream:
        body = stream.read(4000).decode()
    assert "event: resumed" in body, f'the room accepted the resume and never reopened the topic: {body[:400]}'


# `test_the_room_wakes_its_clock_when_the_door_presses_run_now` LIVED HERE — `/kick` went with the clock when
# it moved to the console (the clock is a child of `serve`, not a lifespan task sharing this process's loop
# any more), so there is nothing left in the room to wake.


def test_the_clocks_wait_returns_at_once_when_it_is_kicked():
    """The waiter under the route, on its own."""
    import asyncio

    from core.jobs.scheduler import daemon as daemon_mod

    tick_s = 60.0

    async def drive() -> float:
        stop, kicked = asyncio.Event(), asyncio.Event()
        kicked.set()
        began = time.monotonic()
        await daemon_mod._first_of(stop, kicked, timeout=tick_s)
        return time.monotonic() - began

    waited = asyncio.run(drive())
    # A relation: a kicked wait is over long before its timeout, which a wait that ignored the kick runs to the end.
    assert waited < tick_s / 6, f"a kicked clock still waited {waited:.1f}s of its {tick_s:.0f}s timeout"


def test_two_clocks_in_one_process_do_not_share_a_bound_event():
    """A module-level `asyncio.Event` binds to the first loop that AWAITS IT UNSET."""
    import asyncio
    import sqlite3

    from core.jobs.scheduler import daemon as daemon_mod

    def one_round() -> float:
        clock = daemon_mod.Daemon(sqlite3.connect(":memory:"), tick_s=30.0, loop=SCHEDULER_LOOP)
        began = time.monotonic()
        asyncio.run(daemon_mod._first_of(clock._stop, clock.kicked, timeout=0.3))
        return time.monotonic() - began

    one_round()
    waited = one_round()            # the second run is the whole point
    assert waited > 0.2, f'the second clock in this process waited {waited:.3f}s of its 0.3s tick'


def test_the_room_tells_the_door_where_its_replay_ends():
    """The marker the door's relay reads to tell a leg it asked for from the ones before it."""
    import asyncio

    from core.agent.loop import runbus as runbus_mod

    async def read(marked: bool) -> list[str]:
        runbus_mod.register("t-edge")
        runbus_mod.publish("t-edge", "delta", {"text": "hi"})
        runbus_mod.publish_the_end("t-edge", {"trace_id": "t-edge", "status": "ok"})
        return [name async for name, _ in
                runbus_mod.follow("t-edge", mark_the_live_edge=marked)]

    assert runbus_mod.THE_LIVE_EDGE in asyncio.run(read(True)), 'the room never marks the handover'
    assert runbus_mod.THE_LIVE_EDGE not in asyncio.run(read(False)), 'the marker leaked into the default path'
