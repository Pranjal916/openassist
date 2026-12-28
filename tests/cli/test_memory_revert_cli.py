"""`openassist memory revert ID` — a write the record does not hold is refused, not raised."""

from __future__ import annotations

import argparse

import pytest

from core.cli import memory as memory_mod
from tests.doubles import fresh_db


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


def test_reverting_an_unknown_write_prints_refused_and_exits_one(mem, capsys):
    assert memory_mod._memory_revert(argparse.Namespace(query="no-such-write"), mem) == 1
    assert "refused:" in capsys.readouterr().err


def test_revert_with_no_id_asks_which_write(mem, capsys):
    assert memory_mod._memory_revert(argparse.Namespace(query=""), mem) == 2
    assert "which write?" in capsys.readouterr().err


def test_a_runs_own_shell_cannot_revert_and_nothing_is_written(mem, monkeypatch, capsys):
    from core.runtime import RUN_SHELL_ENV

    monkeypatch.setenv(RUN_SHELL_ENV, "trace-1")
    monkeypatch.setattr(memory_mod, "memory_service",
                        lambda *a, **k: pytest.fail("a run's shell reached the memory service"))
    assert memory_mod._memory_revert(argparse.Namespace(query="any-write"), mem) != 0
    assert "not a tap" in capsys.readouterr().err
