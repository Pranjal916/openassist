"""The clock's kick, now that it is a child process rather than a route in the agent."""

from __future__ import annotations

import os
import signal
import sqlite3
import subprocess
import sys
import time
from pathlib import Path
from unittest import mock

import pytest

REPO = Path(__file__).resolve().parents[2]


def test_runtime_forgets_a_child_nobody_set() -> None:
    from core import runtime

    runtime.set_scheduler_child(None)
    assert runtime.kick_scheduler_child() is False


def test_a_kick_with_no_scheduler_in_this_process_is_a_quiet_no_op() -> None:
    """Every container but web, and a host not running one, has nothing to signal."""
    from core import runtime

    runtime.set_scheduler_child(None)
    try:
        assert runtime.kick_scheduler_child() is False
    finally:
        runtime.set_scheduler_child(None)


def test_a_kick_signals_the_registered_child() -> None:
    """Mutation-proved: comment out the `send_signal` call and this goes red."""
    from core import runtime

    fake = mock.Mock(spec=subprocess.Popen)
    fake.poll.return_value = None
    runtime.set_scheduler_child(fake)
    try:
        assert runtime.kick_scheduler_child() is True
        fake.send_signal.assert_called_once_with(signal.SIGUSR1)
    finally:
        runtime.set_scheduler_child(None)


def test_a_kick_at_a_dead_child_forgets_it_rather_than_signalling_its_old_pid() -> None:
    """A bare pid, kept after its process exited, is a number the kernel is free to reuse for anything."""
    from core import runtime

    dead = mock.Mock(spec=subprocess.Popen)
    dead.poll.return_value = 0
    runtime.set_scheduler_child(dead)
    try:
        assert runtime.kick_scheduler_child() is False
        dead.send_signal.assert_not_called()
        # AND IT STAYS FORGOTTEN: a second kick must not even ask the dead handle again.
        dead.poll.side_effect = AssertionError("asked a forgotten child")
        assert runtime.kick_scheduler_child() is False
    finally:
        runtime.set_scheduler_child(None)


def test_a_kick_whose_signal_cannot_be_delivered_does_not_raise() -> None:
    """The scheduler died between the poll and the signal — a real race, not a hypothetical one."""
    from core import runtime

    fake = mock.Mock(spec=subprocess.Popen)
    fake.poll.return_value = None
    fake.send_signal.side_effect = ProcessLookupError()
    runtime.set_scheduler_child(fake)
    try:
        assert runtime.kick_scheduler_child() is False  # must not raise
    finally:
        runtime.set_scheduler_child(None)


def test_a_kick_refuses_anything_that_is_not_really_a_popen() -> None:
    """THE PRODUCT-SIDE BACKSTOP: a registration that is not a `Popen` at all — a mock built with no `spec`."""
    from core import runtime

    class LooksLikeAPopen:
        def poll(self):
            return None

        def send_signal(self, _sig):
            raise AssertionError("a non-Popen object was signalled")

    runtime.set_scheduler_child(LooksLikeAPopen())
    try:
        assert runtime.kick_scheduler_child() is False
    finally:
        runtime.set_scheduler_child(None)


def test_queue_kick_the_clock_delegates_to_runtime(monkeypatch) -> None:
    """The scheduler's own call site is a thin forward."""
    from core import runtime
    from core.jobs.scheduler import queue as queue_mod

    calls = []
    monkeypatch.setattr(runtime, "kick_scheduler_child", lambda: calls.append(1) or True)
    queue_mod._kick_the_clock()
    assert calls == [1]


@pytest.mark.slow
def test_a_real_daemon_wakes_on_sigusr1_before_its_tick(tmp_path, monkeypatch, capsys) -> None:
    """The real mechanism, end to end: a long tick."""
    from core.cli import entry

    data = tmp_path / "data"
    data.mkdir()
    for key, value in {"OPENASSIST_DATA_DIR": str(data),
                       "OPENASSIST_DB": str(data / "openassist.db"),
                       "OPENASSIST_BRAINS_DIR": str(data / "brains"),
                       "OPENASSIST_SCHEDULE_PATH": str(data / "no-jobs.json"),
                       "OPENASSIST_SCHEDULER": "1"}.items():
        monkeypatch.setenv(key, value)
    env = dict(os.environ)
    (data / "no-jobs.json").write_text('{"jobs": []}', encoding="utf-8")

    # Setup only: the migration's exit code and output matter, not that it is a process.
    assert entry.main(["migrate"]) == 0, capsys.readouterr().err

    proc = subprocess.Popen(
        [sys.executable, "-m", "core.cli", "schedule", "daemon", "--tick", "600"],
        cwd=str(REPO), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)

    def beat() -> int | None:
        conn = sqlite3.connect(data / "openassist.db")
        try:
            row = conn.execute(
                "SELECT beat_ms FROM scheduler_pulse WHERE id = 1").fetchone()
            return int(row[0]) if row and row[0] is not None else None
        finally:
            conn.close()

    try:
        deadline = time.monotonic() + 120.0
        before = None
        while time.monotonic() < deadline:
            if proc.poll() is not None:
                raise AssertionError(f"the daemon exited: {proc.stdout.read()}")
            before = beat()
            if before is not None:
                break
            time.sleep(0.1)
        assert before is not None, "the daemon's clock never beat at all"

        proc.send_signal(signal.SIGUSR1)

        deadline = time.monotonic() + 120.0
        while time.monotonic() < deadline:
            if beat() != before:
                return
            time.sleep(0.1)
        raise AssertionError(
            "the daemon did not go round within 120s of SIGUSR1 — it waits out its own "
            "600s tick instead")
    finally:
        proc.terminate()
        proc.wait(timeout=15)
