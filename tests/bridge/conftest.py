"""A real bridge on a real unix socket, and the engine's side of an attach in front of a probe server."""

from __future__ import annotations

import contextlib
import os
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

import pytest

from core.rooms.bridge.adapters.client import Bridge
from core.rooms.bridge.domain.protocol import CHILD_MEMORY_BYTES, MAX_ROOMS
from core.util import hops

REPO = Path(__file__).resolve().parents[2]
ME = os.getuid()
STDOUT, STDERR = 1, 2
START_WITHIN_S = 60.0


def frame(stream: int, payload: bytes) -> bytes:
    return struct.pack(">BxxxI", stream, len(payload)) + payload


class Engine:
    """`hold_at`: the server's stdout stops being passed on once that many bytes have been, until `release()`. A wall that needs a
    room still mid-flood when something else happens holds it there, rather than racing the flood against a loaded machine."""

    def __init__(self, mode: str, hold_at: int | None = None) -> None:
        self.server = subprocess.Popen(
            [sys.executable, "-m", "tests.bridge.probe", mode], cwd=REPO, stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.here, self.there = socket.socketpair()
        self.sent = 0
        self.hold_at = hold_at
        self._released = threading.Event()
        self._lock = threading.Lock()
        self._heard = bytearray()
        self._hearing = threading.Condition()
        for target in (self._pump_out, self._pump_err, self._pump_in):
            threading.Thread(target=target, daemon=True).start()

    def _send(self, stream: int, chunk: bytes) -> None:
        with self._lock:
            self.here.sendall(frame(stream, chunk))
            self.sent += len(chunk) + 8

    def _pump_out(self) -> None:
        try:
            while chunk := os.read(self.server.stdout.fileno(), 65536):
                if self.hold_at is not None and self.sent >= self.hold_at:
                    self._released.wait()
                self._send(STDOUT, chunk)
        except OSError:
            pass
        finally:
            with contextlib.suppress(OSError):
                self.here.shutdown(socket.SHUT_RDWR)       # the container is gone: the engine ends the stream

    def _pump_err(self) -> None:
        try:
            while chunk := os.read(self.server.stderr.fileno(), 65536):
                self._send(STDERR, chunk)
        except OSError:
            pass

    def _pump_in(self) -> None:
        try:
            while data := self.here.recv(65536):
                self.server.stdin.write(data)
                self.server.stdin.flush()
                with self._hearing:
                    self._heard += data
                    self._hearing.notify_all()
        except OSError:
            pass
        finally:
            self.server.kill()

    def release(self) -> None:
        """Pass the rest of the server's stdout on: the hold `hold_at` set is over."""
        self._released.set()

    def heard_within(self, needle: bytes, seconds: float) -> bool:
        """Whether `needle` has been written to the server's stdin: a call the bridge sent is at the server, not on its way."""
        with self._hearing:
            return self._hearing.wait_for(lambda: needle in self._heard, seconds)

    def started_within(self, seconds: float) -> bool:
        """Whether the server has written its first line: it is up and will read what it is sent."""
        deadline = time.monotonic() + seconds
        while self.sent == 0 and time.monotonic() < deadline:
            time.sleep(0.01)
        return self.sent > 0

    def closed_within(self, seconds: float) -> bool:
        """Whether the bridge let go of the stream: the engine saw end of file and stopped the container."""
        try:
            self.server.wait(seconds)
        except subprocess.TimeoutExpired:
            return False
        return True

    def close(self) -> None:
        self._released.set()
        self.server.kill()
        self.server.wait()
        for end in (self.here, self.there, self.server.stdin, self.server.stdout, self.server.stderr):
            with contextlib.suppress(OSError):
                end.close()


class Running:
    def __init__(self, directory: str, process: subprocess.Popen) -> None:
        self.directory, self.process = directory, process
        self.engines: list[Engine] = []

    def engine(self, mode: str, hold_at: int | None = None) -> Engine:
        engine = Engine(mode, hold_at)
        self.engines.append(engine)
        return engine

    def attach(self, mode: str, room: str = "room1", engine: Engine | None = None, **limits):
        """An engine in front of a probe, handed to the bridge the way the broker hands one over."""
        engine = engine or self.engine(mode)
        opened = Bridge().open(room, engine.there.fileno(), **{"deadline_s": 30, **limits})
        engine.there.close()
        return engine, opened


@pytest.fixture
def start_bridge(monkeypatch):
    running: list[Running] = []

    def start(max_rooms: int = MAX_ROOMS, rooms_uid: int = ME, memory_bytes: int = CHILD_MEMORY_BYTES) -> Running:
        directory = tempfile.mkdtemp(prefix="b", dir="/tmp")
        table = Path(directory) / "uids.table"
        itself = "hop bridge bridge unix\n" if rooms_uid == ME else ""     # its healthcheck's row
        table.write_text(f"group 1\nservice bridge {ME}\nservice rooms {rooms_uid}\nhop rooms bridge unix\n{itself}")
        for key, value in {hops.HOP_DIR_ENV: directory, hops.TABLE_ENV: str(table)}.items():
            monkeypatch.setenv(key, value)
        process = subprocess.Popen(
            [sys.executable, "-c", f"from core.rooms.bridge.adapters.serve import serve; serve(max_rooms={max_rooms}, memory_bytes={memory_bytes})"],
            cwd=REPO, start_new_session=True)
        one = Running(directory, process)
        running.append(one)
        deadline = time.monotonic() + START_WITHIN_S
        while not _listening(directory):
            assert process.poll() is None, "the bridge died before it listened"
            assert time.monotonic() < deadline, "the bridge never listened"
            time.sleep(0.05)
        # The probe above was a connection, so the bridge forked a child for it, which counts as a room until it has exited (the
        # parent reaps it on the next connection). A wall that fills the bridge to the slot must not find it still there.
        while _live_children(process.pid):
            assert time.monotonic() < deadline, "the child the readiness probe made never exited"
            time.sleep(0.05)
        return one

    yield start
    for one in running:
        for engine in one.engines:
            engine.close()
        try:
            os.killpg(one.process.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        one.process.wait()
        shutil.rmtree(one.directory, ignore_errors=True)


def _live_children(pid: int) -> list[str]:
    """The children of `pid` that have not exited (a zombie has, and is reaped on the bridge's next accept)."""
    rows = subprocess.run(["ps", "-A", "-o", "pid=,ppid=,stat="], capture_output=True, text=True, check=True).stdout.splitlines()
    return [row.split()[0] for row in rows if len(row.split()) == 3 and row.split()[1] == str(pid) and not row.split()[2].startswith("Z")]


def _listening(directory: str) -> bool:
    probe = socket.socket(socket.AF_UNIX)
    try:
        probe.connect(f"{directory}/bridge/bridge.sock")
    except OSError:
        return False
    finally:
        probe.close()
    return True


@pytest.fixture
def bridge(start_bridge) -> Running:
    return start_bridge()
