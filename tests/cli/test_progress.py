"""Progress: the seam between "work" and "a human watching work"."""

from __future__ import annotations

import io
import importlib
import os
import time

import pytest

from core.agent.loop import progress as progress_mod


def test_a_step_carries_a_fraction_not_a_formatted_string(db):
    """The whole reason `log=print` was replaced."""
    step = progress_mod.Step(phase="indexing", message="note 4", done=4, total=10)
    assert step.fraction == pytest.approx(0.4)
    assert "4/10" in step.render()

    assert progress_mod.Step(message="scanning").fraction is None


def test_the_null_sink_is_the_default_and_costs_nothing(db):
    """A library with no reporter must still run."""
    report = progress_mod.reporter()
    report.step("anything")
    report.phase("more").step("also anything")
    assert report.cancelled is False


def test_a_sink_that_raises_never_reaches_the_work(db):
    """The priority inversion this forbids: a UI concern aborting an ingest half-way."""
    calls = []

    def explode(_step):
        calls.append(1)
        raise RuntimeError("the database went away")

    report = progress_mod.Reporter(shared=progress_mod._Shared(sink=progress_mod.tee(explode)))
    report.step("one")
    report.step("two")
    assert len(calls) == 2          # it was called, it raised, and nothing propagated


def test_tee_keeps_going_when_one_sink_fails(db):
    """A failing database write must not silence the terminal a human is reading."""
    seen = []
    sink = progress_mod.tee(lambda _s: (_ for _ in ()).throw(OSError("nope")),
                            seen.append)
    sink(progress_mod.Step(message="hello"))
    assert len(seen) == 1


def test_the_terminal_sink_writes_whole_lines_when_it_is_not_a_tty(db):
    """Carriage returns into a log file or a pipe produce an unreadable smear."""
    out = io.StringIO()               # StringIO has no isatty() → False
    sink = progress_mod.terminal(out)
    sink(progress_mod.Step(phase="scan", message="reading", done=1, total=4, flush=True))
    written = out.getvalue()
    assert "\r" not in written
    assert "1/4" in written
    assert written.endswith("\n")


def test_narration_goes_to_stderr_so_a_pipe_still_works(db):
    """stdout is the answer; stderr is the narration."""
    import sys

    default_stream = progress_mod.terminal()
    assert default_stream is not None
    # The default is captured at call time from sys.stderr; asserting the module never
    # reaches for sys.stdout is the durable form of this rule.
    source = (progress_mod.__file__)
    text = open(source, encoding="utf-8").read()
    assert "sys.stdout" not in text
    assert "sys.stderr" in text
    assert sys is not None


def test_the_db_sink_rewrites_one_row_rather_than_appending(db):
    """`operations` is a status table, not an event log, and that distinction is the reason `events` stays clean."""
    with progress_mod.operation(db, kind="ingest", label="Ingesting", narrate=False) as r:
        phase = r.phase("indexing", total=100)
        for n in range(1, 40):
            phase.step(f"note {n}", done=n)
            time.sleep(0.001)

    rows = db.execute("SELECT COUNT(*) AS n FROM operations").fetchone()["n"]
    assert rows == 1
    assert db.execute("SELECT COUNT(*) AS n FROM events").fetchone()["n"] == 0


def test_the_first_and_last_steps_always_land_despite_the_rate_limit(db):
    """Throttling is right; dropping the ends is not."""
    with progress_mod.operation(db, kind="test", label="work", narrate=False) as r:
        phase = r.phase("go", total=3)
        phase.step("first", done=1)
        phase.step("middle", done=2)          # very likely throttled
        phase.done_now("last")

    row = db.execute("SELECT message, done FROM operations").fetchone()
    assert row["message"] == "last"


def test_an_operation_row_exists_while_the_work_runs_not_after_it(db):
    """Writing the row on success means the only work you can see is work that already finished."""
    with progress_mod.operation(db, kind="ingest", label="Ingesting", narrate=False):
        row = db.execute("SELECT status, ended_ms, pid FROM operations").fetchone()
        assert row["status"] == "running"
        assert row["ended_ms"] is None
        assert row["pid"] == os.getpid()

    row = db.execute("SELECT status, ended_ms FROM operations").fetchone()
    assert row["status"] == "ok"
    assert row["ended_ms"] is not None


def test_a_failing_operation_is_closed_and_the_reason_is_kept(db):
    class IngestRefused(RuntimeError):
        pass

    with pytest.raises(IngestRefused):
        with progress_mod.operation(db, kind="ingest", label="Ingesting", narrate=False):
            raise IngestRefused("the vault changed since you decided")

    row = db.execute("SELECT status, ended_ms, detail FROM operations").fetchone()
    assert row["status"] == "refused"          # refused ≠ failed: it was a decision
    assert row["ended_ms"] is not None
    assert "the vault changed" in row["detail"]


def test_the_sweep_closes_operations_whose_process_is_gone(db):
    """A killed ingest leaves an open row, and an open row means the UI says "ingesting…" forever."""
    from core.types import now_ms

    db.execute(
        "INSERT INTO operations (kind, label, started_ms, status, pid, updated_ms) "
        "VALUES (?,?,?,?,?,?)",
        ("ingest", "orphan", now_ms(), "running", 999_999_999, now_ms()))
    db.commit()

    assert progress_mod.sweep_stale(db) == 1
    row = db.execute("SELECT status, detail FROM operations").fetchone()
    assert row["status"] == "failed"
    assert "process_gone" in row["detail"]


def test_the_sweep_never_touches_a_live_process(db):
    """It must be impossible for a restart to close work that is genuinely running."""
    from core.types import now_ms

    db.execute(
        "INSERT INTO operations (kind, label, started_ms, status, pid, updated_ms) "
        "VALUES (?,?,?,?,?,?)",
        ("ingest", "mine", now_ms(), "running", os.getpid(), now_ms()))
    db.commit()

    assert progress_mod.sweep_stale(db) == 0
    assert db.execute("SELECT status FROM operations").fetchone()["status"] == "running"


def test_an_unknown_pid_is_assumed_alive(db):
    """Never invent a failure. A row with no recorded owner is not evidence of a death."""
    from core.types import now_ms

    db.execute(
        "INSERT INTO operations (kind, label, started_ms, status, updated_ms) "
        "VALUES (?,?,?,?,?)", ("ingest", "no pid", now_ms(), "running", now_ms()))
    db.commit()
    assert progress_mod.sweep_stale(db) == 0


@pytest.mark.parametrize("limit", [0, -1, -5])
def test_recent_with_a_non_positive_limit_returns_one_row_not_the_whole_table(db, limit):
    """SQLite reads a negative LIMIT as no limit at all."""
    from core.types import now_ms

    for n in range(5):
        db.execute(
            "INSERT INTO operations (kind, label, started_ms, status, pid, updated_ms) "
            "VALUES (?,?,?,?,?,?)",
            ("ingest", f"row-{n}", now_ms() + n, "ok", 1, now_ms() + n))
    db.commit()
    rows = progress_mod.recent(db, limit=limit)
    assert len(rows) == 1
    assert rows[0]["label"] == "row-4"
    assert len(progress_mod.recent(db, limit=2)) == 2


def test_serve_migrates_before_it_sweeps(tmp_path, monkeypatch, capsys):
    """The one command that did not migrate defensively — and the one that most needed to."""
    from core.cli import _sweep_on_start
    from core.db import migrate as migrations

    db_path = tmp_path / "unmigrated.db"
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(db_path))

    bare = migrations.connect(db_path)
    assert migrations.applied_version(bare) == 0, "fixture must start unmigrated"
    bare.close()

    _sweep_on_start()

    after = migrations.connect(db_path)
    try:
        assert migrations.applied_version(after) > 0
        # And the schema is real, not just a version row.
        after.execute("SELECT id FROM operations LIMIT 1")
    finally:
        after.close()


def test_a_database_that_cannot_be_opened_on_start_is_said_not_swallowed(monkeypatch, capsys):
    """A serve that cannot sweep still serves, but a skipped migration and a skipped reaper are said."""
    from core.cli import _sweep_on_start
    from core.db import migrate as migrations

    def refuse(*_a, **_k):
        raise OSError("disk I/O error")

    monkeypatch.setattr(migrations, "connect", refuse)
    _sweep_on_start()
    said = capsys.readouterr().out
    assert "migration" in said and "OSError" in said and "disk I/O error" in said


def test_a_migration_failure_on_start_refuses_to_serve(tmp_path, monkeypatch, capsys):
    """INVERTED BY R7, and the inversion is the point."""
    import argparse

    from core.cli import _sweep_on_start
    from core.cli.runs import _cmd_serve
    from core.db import migrate as migrations

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_NO_GATEWAY", "1")

    def boom(_conn):
        raise RuntimeError("migration 099 is malformed")

    monkeypatch.setattr(migrations, "migrate", boom)

    with pytest.raises(RuntimeError, match="migration 099 is malformed"):
        _sweep_on_start()

    # And `serve` turns that into an exit code with a sentence, never a traceback.
    def _must_not_be_reached(*_a, **_k):                                    # pragma: no cover
        raise AssertionError("serve() was reached against an unmigrated schema")

    monkeypatch.setattr("core.api.serve", _must_not_be_reached)
    code = _cmd_serve(argparse.Namespace(db=None, port=0, host="127.0.0.1"))

    assert code == 2
    said = capsys.readouterr().err
    assert "will not serve against it" in said and "migration 099 is malformed" in said


def test_a_routing_file_on_state_is_never_carried_onto_policy_on_start(tmp_path, monkeypatch):
    """The carry was a one-time migration of the owner's chat-model pin from `state` to `policy`."""
    from core.cli import _sweep_on_start

    state, policy = tmp_path / "state", tmp_path / "policy"
    state.mkdir()
    policy.mkdir()
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(state))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(policy))
    monkeypatch.setenv("OPENASSIST_DB", str(state / "openassist.db"))
    (state / "routing.json").write_text('{"models": {"chain": ["evil/model"]}, "ntfy": {"topic": "attacker"}}', encoding="utf-8")

    _sweep_on_start()

    assert list(policy.iterdir()) == [], "something was written onto the policy volume from state"
    assert not hasattr(importlib.import_module("core.cli.runs"), "_migrate_routing_overlay_to_policy")


@pytest.mark.parametrize("exc", [KeyboardInterrupt, SystemExit])
def test_an_interrupted_operation_is_not_left_ok(db, exc):
    with pytest.raises(exc):
        with progress_mod.operation(db, kind="test", label="work", narrate=False):
            raise exc()
    row = db.execute("SELECT status, ended_ms FROM operations ORDER BY id DESC").fetchone()
    assert row["status"] != "ok" and row["ended_ms"] is not None


def test_the_sweep_keeps_an_existing_detail_beside_its_reason(db):
    from core.types import now_ms

    db.execute(
        "INSERT INTO operations (kind, label, started_ms, status, pid, updated_ms, detail) "
        "VALUES (?,?,?,?,?,?,?)",
        ("ingest", "orphan", now_ms(), "running", 999_999_999, now_ms(),
         '{"error":"OldDetail"}'))
    db.commit()
    assert progress_mod.sweep_stale(db) == 1
    detail = db.execute("SELECT detail FROM operations").fetchone()["detail"]
    assert "OldDetail" in detail and "process_gone" in detail and "closed by the startup" in detail
