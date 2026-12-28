"""`hops.run` answers SIGTERM in bounded time even with a request in flight."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

import pytest
import yaml

from core.rooms.adapters import serve as rooms_serve
from core.util import hops

REPO = Path(__file__).resolve().parents[2]

SERVER = """
import asyncio, sys
sys.path.insert(0, {repo!r})
from core.util import hops

async def app(scope, receive, send):
    if scope["type"] == "http":
        if scope["path"] == "/slow":
            print("serving", flush=True)
            await asyncio.sleep(120)
        await send({{"type": "http.response.start", "status": 200, "headers": [(b"content-length", b"2")]}})
        await send({{"type": "http.response.body", "body": b"ok"}})

print("ready", flush=True)
hops.run(app, "callee", host="127.0.0.1", port=0, tcp=False, graceful_s={grace!r})
"""


def _serve(tmp: str, grace) -> subprocess.Popen:
    table = Path(tmp) / "uids.table"
    table.write_text(f"group 1\nservice callee {os.getuid()}\nservice caller {os.getuid()}\nhop caller callee unix\n", encoding="utf-8")
    env = {"PATH": os.environ.get("PATH", "/usr/bin:/bin"), hops.HOP_DIR_ENV: tmp, hops.TABLE_ENV: str(table)}
    proc = subprocess.Popen([sys.executable, "-I", "-c", SERVER.format(repo=str(REPO), grace=grace)], env=env, stdout=subprocess.PIPE, text=True)
    assert proc.stdout.readline().strip() == "ready"
    path = hops.socket_path(tmp, "callee")
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if os.path.exists(path):
            return proc
        time.sleep(0.05)
    proc.kill()
    raise AssertionError("the server never bound its socket")


def _ask(tmp: str, path: str) -> socket.socket:
    sock = socket.socket(socket.AF_UNIX)
    sock.settimeout(5)
    sock.connect(hops.socket_path(tmp, "callee"))
    sock.sendall(f"GET {path} HTTP/1.1\r\nHost: callee\r\n\r\n".encode())
    return sock


def _in_flight(tmp: str, proc: subprocess.Popen) -> socket.socket:
    """A `/slow` request the app has begun to serve: the server says so on its stdout."""
    held = _ask(tmp, "/slow")
    assert proc.stdout.readline().strip() == "serving", "the server never began to serve the request"
    return held


def _term_and_time(proc: subprocess.Popen, bound: float) -> float | None:
    began = time.monotonic()
    proc.send_signal(signal.SIGTERM)
    try:
        proc.wait(timeout=bound)
    except subprocess.TimeoutExpired:
        return None
    return time.monotonic() - began


@pytest.fixture
def tmp():
    with tempfile.TemporaryDirectory(prefix="hop") as directory:
        yield directory


def test_a_request_in_flight_does_not_keep_the_process_past_its_grace(tmp):
    grace = 1.0
    proc = _serve(tmp, grace)
    try:
        held = _in_flight(tmp, proc)                               # the request is being served, and never ends by itself
        took = _term_and_time(proc, 60.0)
        held.close()
    finally:
        if proc.returncode is None:
            proc.kill()
        proc.wait()
    assert took is not None, "SIGTERM with a request in flight did not end the process"
    assert took < 10 * grace, f"the process outlived its {grace}s grace by far ({took:.1f}s): it waited for the request"


def test_an_idle_process_ends_at_once(tmp):
    proc = _serve(tmp, 1.0)
    try:
        took = _term_and_time(proc, 15.0)
    finally:
        if proc.returncode is None:
            proc.kill()
        proc.wait()
    assert took is not None and took < 5.0, took


def test_the_default_is_still_to_wait_for_the_request(tmp):
    """The control: with no grace given the process is still there while a request is being served, which is what made the limit necessary and why it is opt-in."""
    proc = _serve(tmp, None)
    try:
        held = _in_flight(tmp, proc)
        took = _term_and_time(proc, 2.0)
        held.close()
    finally:
        if proc.returncode is None:
            proc.kill()
        proc.wait()
    assert took is None


def test_the_rooms_broker_gives_up_on_calls_before_compose_kills_it():
    stop = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))["services"]["rooms"]["stop_grace_period"]
    assert stop.endswith("s") and 0 < rooms_serve.SHUTDOWN_GRACE_S < float(stop[:-1]), (rooms_serve.SHUTDOWN_GRACE_S, stop)
