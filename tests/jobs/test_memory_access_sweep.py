"""`memory_access` keeps 90 days and the nightly curation sweeps it (migration 115)."""

from __future__ import annotations

import sqlite3

import pytest

from core.jobs import builtin as builtin_mod
from core.types import now_ms
from tests.doubles import fresh_db

DAY = 86_400_000


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    c = fresh_db(tmp_path / "m.db")
    yield c
    c.close()


def _rows(conn, *ages_days: float) -> None:
    with conn:
        for age in ages_days:
            conn.execute("INSERT INTO memory_access (ts, run, kind) VALUES (?, ?, 'digest')",
                         (now_ms() - int(age * DAY), f"run-{age}"))


def _runs(conn) -> list[str]:
    return sorted(r[0] for r in conn.execute("SELECT run FROM memory_access"))


def test_the_sweep_drops_rows_older_than_ninety_days_and_keeps_the_rest(conn):
    _rows(conn, 200, 91, 89.9, 1, 0)
    builtin_mod._sweep_old_access(conn)
    assert _runs(conn) == ["run-0", "run-1", "run-89.9"]


def test_the_nightly_curation_sweeps_the_log(conn):
    _rows(conn, 120, 3)
    outcome = builtin_mod.curate_now(conn, attended=False)
    assert outcome.status == "ok", outcome.detail
    assert _runs(conn) == ["run-3"]


def test_the_table_has_the_sweeps_index_and_refuses_a_kind_it_does_not_know(conn):
    assert {r[1] for r in conn.execute("PRAGMA index_list(memory_access)")} >= {
        "idx_memory_access_ts"}
    with pytest.raises(sqlite3.IntegrityError, match="CHECK"):
        conn.execute("INSERT INTO memory_access (ts, run, kind) VALUES (1, 'r', 'peek')")
