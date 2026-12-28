"""A run's stream says it is still there while the run is quiet."""

from __future__ import annotations

import asyncio
import json
import threading

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.api.v1 import _streams as streams_mod
from core.api.v1 import runs as runs_mod
from core.agent.loop import runbus
from tests.doubles import ReplayClient, fresh_db, use_scripted_model
from core.types import now_ms

TOKEN = "heartbeat-token"


#: A heartbeat that cannot fire inside a test: for the ones whose source is never silent, so no mark is expected and none can arrive.
NEVER = 3600.0


def test_a_silent_source_is_marked_with_none_and_loses_nothing():
    """The source stays silent until the reader has been marked twice."""
    async def scenario():
        marked_twice = asyncio.Event()

        async def slow():
            yield ("a", 1)
            await asyncio.wait_for(marked_twice.wait(), timeout=10)
            yield ("b", 2)

        seen = []
        async for frame in streams_mod.heartbeat(slow(), every=0.05):
            seen.append(frame)
            if seen.count(None) >= 2:
                marked_twice.set()
        return seen

    seen = asyncio.run(scenario())
    assert [f for f in seen if f is not None] == [("a", 1), ("b", 2)]
    assert seen.count(None) >= 2, f"the silence between the frames produced {seen.count(None)} marks"
    assert seen[0] == ("a", 1), "a mark came before the first frame, which was not late"


def test_a_failing_source_raises_to_the_reader_and_a_finished_one_ends_it():
    async def broken():
        yield ("a", 1)
        raise RuntimeError("the room dropped")

    async def scenario():
        got = []
        with pytest.raises(RuntimeError, match="the room dropped"):
            async for frame in streams_mod.heartbeat(broken(), every=NEVER):
                got.append(frame)
        return got

    assert asyncio.run(scenario()) == [("a", 1)]


def test_leaving_early_closes_the_source():
    closed = threading.Event()

    async def source():
        try:
            while True:
                yield ("tick", 1)
                await asyncio.sleep(0.01)
        finally:
            closed.set()

    async def scenario():
        beating = streams_mod.heartbeat(source(), every=NEVER)
        async for _ in beating:
            break
        await beating.aclose()

    asyncio.run(scenario())
    assert closed.is_set(), "a reader that left kept the run's subscription open"


def test_a_reader_that_is_cancelled_ends_cancelled_and_closes_the_source():
    closed = threading.Event()

    async def scenario():
        started = asyncio.Event()

        async def quiet():
            try:
                started.set()
                await asyncio.sleep(3600)
                yield ("never", 0)
            finally:
                closed.set()

        async def read():
            async for _ in streams_mod.heartbeat(quiet(), every=NEVER):
                pass

        reader = asyncio.ensure_future(read())
        await asyncio.wait_for(started.wait(), timeout=10)          # the source is open: a reader cancelled before that closes nothing
        reader.cancel()
        with pytest.raises(asyncio.CancelledError):
            await reader

    asyncio.run(scenario())
    assert closed.is_set()


def _has_hello(body: str) -> bool:
    return "event: hello" in body


def _names(body: str) -> list[str]:
    return [line[len("event: "):] for line in body.splitlines() if line.startswith("event: ")]


def _on_first_ping(then):
    """A `react` for `_body_for` that calls `then` once, the first time the reader has been sent a ping."""
    fired: list[bool] = []

    def react(body: str) -> None:
        if not fired and "event: ping" in body:
            fired.append(True)
            then()

    return react


def _body_for(app, until=_has_hello, *, path: str = "/api/v1/events/stream", method: str = "GET", payload: dict | None = None,
              react=None, settle: float = 0.0, bound: float = 10.0) -> str:
    """What `path` sends until `until(body)` holds (`None`: until the response ends), and `settle` seconds more."""
    from core.views.surfaces import live as live_mod

    async def drive() -> str:
        raw = b"" if payload is None else json.dumps(payload).encode()
        headers = [(b"authorization", f"Bearer {TOKEN}".encode()), (b"host", b"testserver")]
        if payload is not None:
            headers += [(b"content-type", b"application/json"), (b"content-length", str(len(raw)).encode())]
        scope = {
            "type": "http", "asgi": {"version": "3.0", "spec_version": "2.3"},
            "http_version": "1.1", "method": method, "path": path,
            "raw_path": path.encode(), "query_string": b"", "root_path": "",
            "headers": headers,
            "server": ("testserver", 80), "client": ("testclient", 1), "scheme": "http",
        }
        sent: asyncio.Queue = asyncio.Queue()
        request = [{"type": "http.request", "body": raw, "more_body": False}]

        async def receive():
            if request:
                return request.pop()
            await asyncio.sleep(3600)
            return {"type": "http.disconnect"}  # pragma: no cover

        async def send(message):
            await sent.put(message)

        task = asyncio.ensure_future(app(scope, receive, send))
        chunks: list[bytes] = []
        ended = False

        async def read(stop_when) -> None:
            nonlocal ended
            while True:
                message = await sent.get()
                chunks.append(message.get("body", b""))
                body = b"".join(chunks).decode()
                if react is not None:
                    react(body)
                if message["type"] == "http.response.body" and not message.get("more_body", False):
                    ended = True
                    return
                if stop_when is not None and stop_when(body):
                    return

        try:
            try:
                async with asyncio.timeout(bound):
                    await read(until)
            except TimeoutError:
                return b"".join(chunks).decode()
            if settle and not ended:
                try:
                    async with asyncio.timeout(settle):
                        await read(None)
                except TimeoutError:
                    pass
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await live_mod.shutdown_all()
        return b"".join(chunks).decode()

    return asyncio.run(drive())


@pytest.fixture
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setattr(streams_mod, "STREAM_PING_S", 0.05)
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    runbus._reset_for_tests()
    client = TestClient(create_app(path))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, conn
    conn.close()
    runbus._reset_for_tests()


@pytest.fixture
def quiet_model(monkeypatch):
    """A model that says nothing until the test sets the event it yields, however long that is (10 s at the most, so a
    reader that is never pinged still ends the run and fails on what it saw)."""
    answer = threading.Event()

    class Quiet(ReplayClient):
        def chat(self, *args, **kwargs):
            answer.wait(10)
            return super().chat(*args, **kwargs)

    use_scripted_model(monkeypatch, lambda *a, **k: Quiet([{"text": "forty two"}] * 8))
    yield answer
    answer.set()


def test_a_chat_turn_pings_while_the_model_is_quiet(wired, quiet_model):
    client, _conn = wired
    session = client.post("/api/v1/sessions", json={"title": "quiet"}).json()
    body = _body_for(client.app, until=None, path=f"/api/v1/sessions/{session['id']}/chat", method="POST",
                     payload={"content": "six times seven", "model": "openassist-auto"},
                     react=_on_first_ping(quiet_model.set))
    names = _names(body)
    assert names[0] == "accepted"
    assert "ping" in names, f"a silent model with a 0.05 s heartbeat said nothing: {names}"
    assert names[-1] in runbus.TERMINAL, f"the pings must not end or reorder the stream: {names}"


def test_a_followed_run_pings_while_it_is_quiet(wired):
    client, conn = wired
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES ('hb-run', 'task', 'work', 'hard', 'claude', ?, 'running')", (now_ms(),))
    conn.commit()
    runbus.register("hb-run")

    body = _body_for(client.app, until=None, path="/api/v1/runs/hb-run/stream",
                     react=_on_first_ping(lambda: runbus.publish("hb-run", "done", {"status": "ok"})))
    names = _names(body)
    assert names[0] == "accepted"
    assert "ping" in names, names
    assert names[-1] == "done", names
    assert names.count("done") == 1, f'a ping counted as a frame and skipped the stored-row answer: {names}'


@pytest.fixture
def live_app(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setattr(runs_mod, "_ENDPOINT_PING_S", 0.05)
    path = tmp_path / "openassist.db"
    fresh_db(path).close()
    return create_app(path), path


def test_a_quiet_live_stream_pings_so_a_proxy_does_not_reap_it(live_app):
    app, _path = live_app
    body = _body_for(app, lambda body: _has_hello(body) and "event: ping" in body)
    assert "event: hello" in body
    assert "event: ping" in body, body


def _hello(body: str) -> dict:
    for block in body.split("\n\n"):
        if block.startswith("event: hello"):
            return json.loads(block.split("data: ", 1)[1])
    raise AssertionError(f"no hello in {body!r}")


def test_a_live_stream_over_a_failing_watcher_stops_pinging_so_the_tab_can_see_it_stall(live_app, monkeypatch):
    """The endpoint's own ping used to keep every tab reading "live" over a feed that had stopped."""
    from core.views.surfaces import live as live_mod

    app, path = live_app
    watcher = live_mod.watcher_for(path)
    monkeypatch.setattr(watcher, "ensure_running", lambda: None)     # no poll task: the failure stays as set
    watcher.last_error = "OSError: disk hiccup"
    body = _body_for(app, settle=0.6)
    assert "event: hello" in body, "the tab still connects and is told the world as it was"
    assert "event: ping" not in body, body


def test_hello_tells_the_tab_whether_the_feed_behind_it_is_working(live_app, monkeypatch):
    """A tab reconnecting over a failing watcher is sent the cached world in its first frames."""
    from core.views.surfaces import live as live_mod

    app, path = live_app
    assert _hello(_body_for(app))["feed_error"] is None

    watcher = live_mod.watcher_for(path)
    monkeypatch.setattr(watcher, "ensure_running", lambda: None)
    watcher.last_error = "OSError: disk hiccup"
    assert _hello(_body_for(app))["feed_error"] == "OSError: disk hiccup"


def test_a_watcher_that_has_hung_stops_the_pings_and_flags_hello_too(live_app, monkeypatch):
    """Nothing raised, so `last_error` is empty: the age of the last good poll is the only evidence."""
    import time

    from core.views.surfaces import live as live_mod

    app, path = live_app
    watcher = live_mod.watcher_for(path)
    monkeypatch.setattr(watcher, "ensure_running", lambda: None)
    watcher._started = watcher._last_good = time.monotonic() - 3600
    body = _body_for(app, settle=0.6)
    assert _hello(body)["feed_error"]
    assert "event: ping" not in body, body
