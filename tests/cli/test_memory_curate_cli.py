"""`openassist memory curate` is a human at a terminal pressing the same tap `schedule run` presses."""

from __future__ import annotations

import argparse

import pytest

from core.cli import memory as memory_mod
from core.inference import model as model_mod
from core.memory.adapters import folder
from core.memory.adapters import store
from core.runtime import RUN_SHELL_ENV
from tests.doubles import use_job_model, write_note
from tests.memory.test_curate import Scripted
from tests.doubles import fresh_db

DAY = "2026-09-23"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


def _day_with(mem, *claims):
    lines = "\n".join(f"- {text} — you, chat, {DAY}" for text in claims)
    write_note(folder.daily_path(DAY), f"# {DAY}\n{lines}")


def _scripted_answer(monkeypatch) -> None:
    answer = {"promote": [{"from": "D1", "claim": "The NAS is called wrenlow.",
                          "quote": "The NAS is called wrenlow"}], "supersede": []}
    use_job_model(monkeypatch, Scripted(answer))
    monkeypatch.setattr(model_mod, "local_default", lambda: "m")


@pytest.mark.parametrize("typed_by_run", ["trace-room", ""])
def test_a_cli_curate_typed_by_a_runs_own_shell_curates_unattended(mem, monkeypatch, capsys,
                                                                   typed_by_run):
    """`typed_by_run=""` is the control: a real terminal, nothing in the agent's shell set — the line is promoted."""
    if typed_by_run:
        monkeypatch.setenv(RUN_SHELL_ENV, typed_by_run)
    else:
        monkeypatch.delenv(RUN_SHELL_ENV, raising=False)
    _day_with(mem, "The NAS is called wrenlow")
    _scripted_answer(monkeypatch)

    code = memory_mod._memory_curate(argparse.Namespace(query=DAY), mem)

    assert code == 0
    err = capsys.readouterr().err
    if typed_by_run:
        assert not store.resolve(folder.MEMORY_FILE).exists(), "a run's own shell typed this and still wrote the head"
        assert "The NAS is called wrenlow." in folder.read(folder.PENDING_FILE)
        assert typed_by_run in err and "not a tap" in err
    else:
        assert "The NAS is called wrenlow." in folder.read(folder.MEMORY_FILE)
        assert not store.resolve(folder.PENDING_FILE).exists()
        assert "not a tap" not in err
