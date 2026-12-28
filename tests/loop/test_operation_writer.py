"""Who owns an open `operations` row, now that every service is pid 1."""

from __future__ import annotations

import os

import pytest

from core import runtime
from tests.doubles import fresh_db
from core.agent.loop import progress as progress_mod
from core.agent.loop import reap as activity_mod
from core.types import now_ms


@pytest.fixture
def as_role(monkeypatch):
    """Claim a service role for this process, and give it back afterwards."""
    def claim(role: str) -> int:
        monkeypatch.setenv(runtime.ROLE_ENV, role)
        runtime.mark_service()
        return runtime.process_started_ms()
    yield claim
    monkeypatch.delenv(runtime.ROLE_ENV, raising=False)
    runtime.mark_service()


def open_row(conn, *, writer, pid, started_ms, trace_id=None) -> None:
    conn.execute(
        "INSERT INTO operations (kind, label, started_ms, status, pid, updated_ms, "
        "trace_id, writer) VALUES ('chat', 'q', ?, 'running', ?, ?, ?, ?)",
        (started_ms, pid, started_ms, trace_id, writer))
    if trace_id:
        conn.execute(
            "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
            "cap_max_wall_s) VALUES (?, 'q', 'work', 'cheap', 'x', ?, 'running', 1800)",
            (trace_id, started_ms))
    conn.commit()


def status_of(conn) -> str:
    return conn.execute("SELECT status FROM operations").fetchone()["status"]


def test_a_previous_incarnation_of_me_is_closed_though_its_pid_answers(db, as_role):
    """Same role, started before I did, and a pid that is alive — because it is mine."""
    start = as_role("console")
    open_row(db, writer="console", pid=os.getpid(), started_ms=start - 60_000)

    assert progress_mod.sweep_stale(db) == 1
    assert status_of(db) == "failed"
    assert "previous console" in db.execute("SELECT detail FROM operations").fetchone()["detail"]


def test_another_services_row_survives_both_sweeps(db, as_role):
    """A sweep closes its own work and nobody else's."""
    start = as_role("console")
    open_row(db, writer="agent", pid=999_999_999, started_ms=start - 60_000,
             trace_id="in-the-room")

    assert progress_mod.sweep_stale(db) == 0
    assert activity_mod.reap_orphans(db) == []
    assert status_of(db) == "running"


def test_a_row_the_old_role_name_stamped_is_still_mine_to_sweep(db, as_role):
    """The service rename (cell -> agent, web -> console) retitled `OPENASSIST_ROLE`."""
    start = as_role("agent")
    open_row(db, writer="cell", pid=999_999_999, started_ms=start - 60_000)

    assert progress_mod.sweep_stale(db) == 1
    assert status_of(db) == "failed"
    # NORMALIZED IN THE MESSAGE TOO: "cell" is a retired name nothing reading this log today
    # would recognise, so the detail says what opened the row in today's vocabulary.
    assert "previous agent" in db.execute("SELECT detail FROM operations").fetchone()["detail"]


def test_a_row_claiming_my_own_pid_from_before_i_started_is_closed(db, as_role):
    """The upgrade window: rows written before migration 079 carry no writer at all."""
    start = as_role("console")
    open_row(db, writer=None, pid=os.getpid(), started_ms=start - 60_000)

    assert progress_mod.sweep_stale(db) == 1
    assert status_of(db) == "failed"


def test_a_row_with_no_writer_and_another_live_pid_is_left_alone(db, monkeypatch):
    """Host behaviour, unchanged: nothing claimed a role, the pid is somebody else's and it answers."""
    monkeypatch.setattr(runtime, "_role", None)
    open_row(db, writer=None, pid=os.getppid(), started_ms=now_ms() - 60_000)

    assert progress_mod.sweep_stale(db) == 0
    assert status_of(db) == "running"


def test_a_row_this_process_opened_is_never_closed_by_its_own_sweep(db, as_role):
    """The sweep runs at startup, but nothing stops a later call."""
    as_role("console")
    with progress_mod.operation(db, "ingest", "reading the mail", narrate=False):
        assert progress_mod.sweep_stale(db) == 0
        assert status_of(db) == "running"
        row = db.execute("SELECT writer, pid FROM operations").fetchone()
        assert row["writer"] == "console", "the row does not say which service opened it"
        assert row["pid"] == os.getpid()


def test_a_command_run_inside_a_container_claims_no_role(monkeypatch, tmp_path):
    """`docker compose exec agent openassist …` inherits OPENASSIST_ROLE=agent."""
    monkeypatch.setenv(runtime.ROLE_ENV, "agent")
    monkeypatch.setattr(runtime, "_role", None)      # nothing claimed it; the suite is shared
    conn = fresh_db(tmp_path / "exec.db")
    try:
        with progress_mod.operation(conn, "ingest", "one-off", narrate=False):
            pass
        assert conn.execute("SELECT writer FROM operations").fetchone()["writer"] is None
    finally:
        conn.close()


def test_the_door_claims_its_role_before_it_sweeps(monkeypatch):
    """THE HALF OF THIS THAT FIXES THE LIVE DEFECT, and it lives at an entry point no unit test reaches."""
    import argparse

    from core import api as api_mod
    from core.cli import runs as runs_mod

    seen = {}
    monkeypatch.setenv(runtime.ROLE_ENV, "console")
    monkeypatch.setattr(runtime, "_role", None)
    monkeypatch.setattr(runs_mod, "_warn_if_this_is_a_brand_new_database", lambda: None)
    monkeypatch.setattr(runs_mod, "_sweep_on_start",
                        lambda: seen.update(at_sweep=runtime.service_role()))
    monkeypatch.setattr(runs_mod, "_start_children", lambda active: None)
    monkeypatch.setattr(api_mod, "serve", lambda **kw: seen.update(at_serve=runtime.service_role()))

    runs_mod._cmd_serve(argparse.Namespace(db=None, port=None, host=None, reload=False,
                                           open=False, print_link=False))
    assert seen.get("at_sweep") == "console", 'the door swept before it knew which service it was'
    assert seen.get("at_serve") == "console"
