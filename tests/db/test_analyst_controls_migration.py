"""113 adds `analyst_controls`: on a fresh database, and on one that stopped at 112 and is brought forward."""

from __future__ import annotations

from core.db import migrate as migrations

COLUMNS = {"id", "trace_id", "run_ms", "seeded", "caught", "total", "missed", "duration_ms"}


def _columns(conn) -> set[str]:
    return {r[1] for r in conn.execute("PRAGMA table_info(analyst_controls)")}


def test_a_fresh_database_has_the_table(tmp_path):
    conn = migrations.connect(tmp_path / "fresh.db")
    assert 113 in migrations.migrate(conn)
    assert _columns(conn) == COLUMNS


def test_a_database_at_112_is_brought_forward_with_its_rows_intact(tmp_path, monkeypatch):
    conn = migrations.connect(tmp_path / "old.db")
    real = migrations.discover
    monkeypatch.setattr(migrations, "discover", lambda: [m for m in real() if m[0] <= 112])
    migrations.migrate(conn)
    conn.execute("INSERT INTO analyst_runs (started_ms) VALUES (7)")
    conn.commit()
    assert migrations.applied_version(conn) == 112 and not _columns(conn)
    monkeypatch.setattr(migrations, "discover", real)
    assert migrations.migrate(conn) == [v for v, _, _ in real() if v > 112]
    assert _columns(conn) == COLUMNS
    assert conn.execute("SELECT started_ms FROM analyst_runs").fetchone()[0] == 7
