"""Stop reaches a command that is running: the runner kills the process group of every command a run
has going, wherever the command runs.
"""

from __future__ import annotations

import os
import shutil
import socket
import tempfile
import threading
import time
from pathlib import Path

import pytest

from core.sandbox.runner import client as client_mod
from core.sandbox.runner import protocol
from core.sandbox.runner import server as server_mod
from core.sandbox.runner.protocol import SOCKET_ENV
from core.sandbox.host import HostSandbox
from tests.procs import gone

ENV = {"PATH": os.environ.get("PATH", "/usr/bin:/bin")}
#: How long a wall waits for a command to start, or to be gone once cancelled. Generous, because a loaded machine is slow, and still
#: far short of the `sleep 7x` each command would otherwise run for: a cancel that did not stop it cannot pass inside it.
WAIT_S = 30.0


def _sleep(whole: int) -> str:
    """A `sleep` whose command line no other run on this machine shares: its fraction is this process's pid."""
    return f"sleep {whole}.{os.getpid()}"


def _run_in_background(tmp_path, command: str, trace: str, out: list) -> threading.Thread:
    def go():
        out.append((time.monotonic(), protocol.run_shell(command, cwd=tmp_path, env=ENV, timeout_s=60.0, trace_id=trace)))

    thread = threading.Thread(target=go, daemon=True)
    thread.start()
    return thread


def _wait_until_running(trace: str) -> None:
    deadline = time.monotonic() + WAIT_S
    while time.monotonic() < deadline:
        if protocol._LIVE.get(trace):
            return
        time.sleep(0.02)
    raise AssertionError("the command never registered as running")


def test_cancel_kills_the_whole_group_of_a_running_command_and_says_so(tmp_path):
    out: list = []
    napping = _sleep(71)
    thread = _run_in_background(tmp_path, f"{napping} & {napping}; echo never", "t-stop", out)
    _wait_until_running("t-stop")
    began = time.monotonic()

    assert protocol.cancel("t-stop") == 1
    thread.join(timeout=WAIT_S)

    # A relation, not a stopwatch: the command ended inside the wait, far short of the 71 s it would run, and says the cancel did it.
    assert not thread.is_alive() and time.monotonic() - began < WAIT_S
    status, exit_code, raw = out[0][1]
    assert b"stopped by you" in raw and b"never" not in raw
    assert gone(napping, within_s=WAIT_S), "the command, or the grandchild it started, is still running"


def test_cancel_names_a_run_and_takes_only_that_runs_commands(tmp_path):
    mine, theirs = [], []
    t_mine = _run_in_background(tmp_path, "sleep 72.01", "t-mine", mine)
    t_theirs = _run_in_background(tmp_path, "sleep 72.02", "t-theirs", theirs)
    _wait_until_running("t-mine")
    _wait_until_running("t-theirs")

    protocol.cancel("t-mine")
    t_mine.join(timeout=WAIT_S)

    assert not t_mine.is_alive() and t_theirs.is_alive(), "another run's command was taken with it"
    protocol.cancel("t-theirs")
    t_theirs.join(timeout=WAIT_S)


def test_a_command_that_has_finished_is_no_longer_there_to_cancel(tmp_path):
    protocol.run_shell("true", cwd=tmp_path, env=ENV, timeout_s=5.0, trace_id="t-done")
    assert protocol.cancel("t-done") == 0
    assert "t-done" not in protocol._LIVE


@pytest.fixture
def listening():
    sock_dir = tempfile.mkdtemp(prefix="oa-rs-")
    sock_path = str(Path(sock_dir) / "runner.sock")
    threading.Thread(target=server_mod.serve, args=(sock_path,), daemon=True).start()
    try:
        deadline = time.monotonic() + WAIT_S
        while True:
            try:
                probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                probe.settimeout(0.1)
                probe.connect(sock_path)
                probe.close()
                break
            except OSError:
                if time.monotonic() >= deadline:
                    raise RuntimeError("the runner never started accepting connections") from None
                time.sleep(0.02)
        yield sock_path
    finally:
        shutil.rmtree(sock_dir, ignore_errors=True)


def test_the_runner_takes_a_cancel_on_its_socket_while_a_command_waits_on_another_connection(listening, tmp_path, monkeypatch):
    monkeypatch.setenv(SOCKET_ENV, listening)
    out: list = []
    napping = _sleep(73)
    thread = _run_in_background(tmp_path, napping, "t-socket", out)
    _wait_until_running("t-socket")

    assert client_mod.cancel("t-socket") == 1
    thread.join(timeout=WAIT_S)

    assert not thread.is_alive()
    assert gone(napping, within_s=WAIT_S)


def test_a_cancel_with_no_runner_is_nothing_to_cancel_not_an_error(monkeypatch):
    monkeypatch.delenv(SOCKET_ENV, raising=False)
    assert client_mod.cancel("t-nobody") == 0


def test_the_host_driver_cancels_through_the_same_registry(tmp_path):
    out: list = []
    thread = _run_in_background(tmp_path, "sleep 74.01", "t-host", out)
    _wait_until_running("t-host")

    assert HostSandbox().cancel("t-host") == 1
    thread.join(timeout=WAIT_S)
    assert not thread.is_alive()
