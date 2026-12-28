"""The room as a process: its health route, and that it dies when it is told to."""

from __future__ import annotations

import os
import signal
import socket
import subprocess
import sys
import time

import pytest
from fastapi.testclient import TestClient

from core import runtime
from tests.doubles import fresh_db

pytestmark = pytest.mark.slow


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_the_room_answers_liveness_without_a_bearer(tmp_path, monkeypatch):
    """A compose healthcheck carries no bearer and the image has no curl."""
    from core.cell.app import create_app
    from core.db import migrate as migrations

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    conn = fresh_db(tmp_path / "openassist.db")
    expected = migrations.applied_version(conn)
    conn.close()

    monkeypatch.setenv("OPENASSIST_ROLE", "agent")
    monkeypatch.setattr(runtime, "_role", None)
    with TestClient(create_app()) as client:
        answer = client.get("/healthz")
        # CLAIMED IN THE LIFESPAN, and nothing else in the suite reaches that line.
        assert runtime.service_role() == "agent"

    assert answer.status_code == 200
    body = answer.json()
    assert body["status"] == "ok" and body["service"] == "agent"
    assert body["schema_version"] == expected
    # The clock is a child of `serve` now (`core.cli.childprocs`), never a lifespan task sharing this
    # process's loop — a room reporting one running would mean the move did not actually happen.
    assert "clock" not in body, body


@pytest.mark.skipif(os.name != "posix", reason="SIGTERM is a POSIX signal")
def test_the_room_exits_on_sigterm_rather_than_waiting_to_be_killed(tmp_path, monkeypatch, capsys):
    """DRIVEN AS A REAL PROCESS AND A REAL SIGNAL, because that is the only way to catch it."""
    from core.cli import entry

    port = _free_port()
    for key, value in {
        "OPENASSIST_DATA_DIR": str(tmp_path),
        "OPENASSIST_DB": str(tmp_path / "openassist.db"),
        "OPENASSIST_CELL_PORT": str(port),
        "OPENASSIST_BIND_ADDR": "127.0.0.1",
        "OPENASSIST_NO_GATEWAY": "1",
    }.items():
        monkeypatch.setenv(key, value)
    env = dict(os.environ)
    # Setup only: the migration's exit code and output matter, not that it is a process.
    assert entry.main(["migrate"]) == 0, capsys.readouterr().err

    room = subprocess.Popen([sys.executable, "-m", "core.cli", "cell"],
                            env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    try:
        deadline = time.monotonic() + 180                  # a deadline, not a stopwatch: a loaded CI box took over 30 s to import
        while time.monotonic() < deadline:
            with socket.socket() as probe:
                probe.settimeout(0.5)
                if probe.connect_ex(("127.0.0.1", port)) == 0:
                    break
            if room.poll() is not None:
                out = room.communicate()[0].decode(errors="replace")
                pytest.fail(f"the room exited before it listened:\n{out}")
            time.sleep(0.25)
        else:
            pytest.fail("the room never listened")

        room.send_signal(signal.SIGTERM)
        try:
            room.wait(timeout=10)
        except subprocess.TimeoutExpired:
            pytest.fail(
                "the room ignored SIGTERM for 10s — in a container that is the full "
                "stop_grace_period and then a SIGKILL mid-tick, which is the exact "
                "failure this item exists to prevent")
    finally:
        if room.poll() is None:                                            # pragma: no cover
            room.kill()
        room.wait(timeout=10)

    # 0 for a clean exit, or -SIGTERM if uvicorn re-raised it; both mean it acted on the
    # signal. What must never happen is the timeout above.
    assert room.returncode in (0, -signal.SIGTERM), room.returncode


def test_the_room_says_whether_its_runner_answers_for_the_door_to_list(tmp_path, monkeypatch):
    """The door cannot reach the runner (its socket is on this side), so `/health` reads it from here: absent with no runner named, else a bool."""
    from core.cell.app import create_app
    from core.sandbox.runner import client as runner_client

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    fresh_db(tmp_path / "openassist.db").close()
    monkeypatch.setenv("OPENASSIST_ROLE", "agent")
    monkeypatch.setattr(runtime, "_role", None)
    with TestClient(create_app()) as client:
        monkeypatch.setattr(runner_client, "answers", lambda *a, **k: None)
        assert "runner" not in client.get("/healthz").json()
        monkeypatch.setattr(runner_client, "answers", lambda *a, **k: False)
        assert client.get("/healthz").json()["runner"] is False
        monkeypatch.setattr(runner_client, "answers", lambda *a, **k: True)
        assert client.get("/healthz").json()["runner"] is True
