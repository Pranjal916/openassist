"""137 drops what only the retired Gmail and Calendar sync wrote, and touches no note and nothing in memory."""

from __future__ import annotations

import pytest

from core.db import migrate as migrations

GONE = ("connector_state", "connector_backfill", "connector_message_failures")


def _tables(conn) -> set[str]:
    return {r[0] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}


@pytest.fixture
def at_136(tmp_path, monkeypatch):
    conn = migrations.connect(tmp_path / "old.db")
    real = migrations.discover
    monkeypatch.setattr(migrations, "discover", lambda: [m for m in real() if m[0] <= 136])
    migrations.migrate(conn)
    assert migrations.applied_version(conn) == 136 and set(GONE) <= _tables(conn)
    with conn:
        conn.execute("INSERT INTO connector_state (slug, cursor, last_sync_ms, last_error, notes_written) VALUES ('gmail', '88', 5, NULL, 3000)")
        conn.execute("INSERT INTO connector_backfill (slug, frontier_ms, done, messages_written, last_run_ms) VALUES ('gmail', 1, 0, 8000, 6)")
        conn.execute("INSERT INTO connector_message_failures (slug, message_id, first_seen_ms, last_seen_ms, attempts) VALUES ('gmail', 'm1', 1, 2, 3)")
        for job in ("mail", "calendar", "mail_backfill", "curate", "weekly-roundup"):
            conn.execute("INSERT INTO job_runs (job, scheduled_for, status) VALUES (?, 1, 'ok')", (job,))
            conn.execute("INSERT INTO job_runs (job, scheduled_for, status) VALUES (?, 2, 'queued')", (job,))
        for path in ("sources/gmail/2026-08-15-a-1.md", "sources/gcalendar/2026-08-16-b.md", "memory/2026-09-23.md", "MEMORY.md"):
            conn.execute("INSERT INTO notes (ns, path, body, sha256, created_ts, indexed_ts, origin) VALUES ('memory', ?, 'body', 's', 1, 1, ?)",
                         (path, "connector:gmail" if path.startswith("sources/gmail") else "store"))
        conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, job) VALUES ('t-mail', '[job] mail', 'memory', 'cheap', 'builtin', 1, 'ok', 'mail')")
    monkeypatch.setattr(migrations, "discover", real)
    return conn


def test_a_fresh_database_never_has_the_sync_tables(tmp_path):
    conn = migrations.connect(tmp_path / "fresh.db")
    assert 137 in migrations.migrate(conn)
    assert not set(GONE) & _tables(conn)


def test_a_database_at_136_loses_the_cursors_and_the_dead_jobs_rows_and_nothing_else(at_136):
    notes = at_136.execute("SELECT path, origin, body FROM notes ORDER BY path").fetchall()
    runs = at_136.execute("SELECT trace_id, job, status FROM runs ORDER BY trace_id").fetchall()
    kept = at_136.execute("SELECT job, scheduled_for, status FROM job_runs WHERE job NOT IN ('mail', 'calendar', 'mail_backfill') "
                          "ORDER BY job, scheduled_for").fetchall()
    assert len(kept) == 4

    assert migrations.migrate(at_136)[0] == 137

    assert not set(GONE) & _tables(at_136)
    assert at_136.execute("SELECT COUNT(*) FROM job_runs WHERE job IN ('mail', 'calendar', 'mail_backfill')").fetchone()[0] == 0
    assert at_136.execute("SELECT job, scheduled_for, status FROM job_runs ORDER BY job, scheduled_for").fetchall() == kept, (
        "another job's rows were touched")
    assert at_136.execute("SELECT path, origin, body FROM notes ORDER BY path").fetchall() == notes, "a note changed"
    assert at_136.execute("SELECT trace_id, job, status FROM runs ORDER BY trace_id").fetchall() == runs, "the spend ledger changed"


def test_the_migration_is_a_no_op_the_second_time(at_136):
    migrations.migrate(at_136)
    assert migrations.migrate(at_136) == []
    assert migrations.applied_version(at_136) == max(v for v, _, _ in migrations.discover())


def test_the_migration_names_no_table_of_memory():
    """The statements, read as they are: drops of the three cursor tables and a delete from `job_runs`, nothing else."""
    path = next(p for v, _, p in migrations.discover() if v == 137)
    code = "\n".join(line for line in path.read_text(encoding="utf-8").splitlines() if not line.startswith("--"))
    statements = [s.strip().rstrip(";") for s in migrations.statements(code)]
    assert sorted(s for s in statements if s.startswith("DROP")) == sorted(f"DROP TABLE IF EXISTS {t}" for t in GONE)
    deletes = [s for s in statements if s.startswith("DELETE")]
    assert deletes == ["DELETE FROM job_runs WHERE job IN ('mail', 'calendar', 'mail_backfill')"]
    assert len(statements) == len(GONE) + 1
