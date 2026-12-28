"""Whether a curate occurrence writes `MEMORY.md` depends on who started it."""

from __future__ import annotations

import asyncio

import pytest

from core.clients import cell as cell_client
from core.jobs import builtin as builtin_mod
from core.memory.adapters import clock as clock_mod
from core.memory.adapters import folder
from core.memory.adapters import store
from core.jobs.scheduler import queue as queue_mod
from core.jobs.scheduler.daemon import run_job
from core.jobs.scheduler.schedule import Job
from tests.doubles import fresh_db, use_job_model, write_note
from tests.memory.test_curate import Scripted
from tests.security.attacks import attack
from core.agent.loop.bootstrap import SCHEDULER_LOOP

# `run_curate_job` never takes an explicit day — it always curates "yesterday"
# (`core.memory.adapters.clock.memory_day`'s own default).
DAY = "2026-09-23"
LA = "America/Los_Angeles"


@pytest.fixture
def mem(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    # Nothing is pushed to an agent whether one is configured or not: the job asks from a box.
    monkeypatch.setattr(cell_client, "configured", lambda: False)
    # Pinned to `DAY` regardless of the real clock, for the same reason `DAY` is a literal.
    monkeypatch.setattr(clock_mod, "memory_day", lambda *a, **k: DAY)
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


def _curate_job() -> Job:
    return Job(box="console", name=builtin_mod.CURATE_JOB, task="curate", handler="curate",
              every="day", at="03:00", tz=LA)


def _day_with(mem, *claims):
    lines = "\n".join(f"- {text} — you, chat, {DAY}" for text in claims)
    write_note(folder.daily_path(DAY), f"# {DAY}\n{lines}")


def _scripted_answer(monkeypatch, answer: dict) -> None:
    """The model's answer, asked in this process: the only way a real occurrence asks."""
    use_job_model(monkeypatch, Scripted(answer))


_PROMOTE_PLAN = {"promote": [{"from": "D1", "claim": "The NAS is called wrenlow.",
                             "quote": "The NAS is called wrenlow"}], "supersede": []}


@attack("gh-581")
def test_the_nightly_ticks_own_claim_never_writes_the_head(mem, monkeypatch):
    """`queue_mod.claim`'s own default is `tapped=False`."""
    _day_with(mem, "The NAS is called wrenlow")
    _scripted_answer(monkeypatch, _PROMOTE_PLAN)
    job_run_id = queue_mod.claim(mem, builtin_mod.CURATE_JOB, 1)   # tapped: False, default
    result = asyncio.run(run_job(mem, _curate_job(), 1, job_run_id=job_run_id, loop=SCHEDULER_LOOP))
    assert result.status == "ok"
    assert not store.resolve(folder.MEMORY_FILE).exists()
    assert "The NAS is called wrenlow." in folder.read(folder.PENDING_FILE)
    assert "held pending" in result.reason


@attack("gh-581")
def test_a_curate_job_run_with_no_tapped_value_is_unattended(mem, monkeypatch):
    """`run_curate_job`'s own default is the fail-closed reading."""
    _day_with(mem, "The NAS is called wrenlow")
    _scripted_answer(monkeypatch, _PROMOTE_PLAN)
    outcome = builtin_mod.run_curate_job(mem, _curate_job())
    assert outcome.status == "ok"
    assert not store.resolve(folder.MEMORY_FILE).exists()
    assert "The NAS is called wrenlow." in folder.read(folder.PENDING_FILE)


def test_a_human_pressed_run_now_promotes_the_same_day_for_real(mem, monkeypatch):
    """Negative control: the identical day and the identical model answer."""
    _day_with(mem, "The NAS is called wrenlow")
    _scripted_answer(monkeypatch, _PROMOTE_PLAN)
    job_run_id = queue_mod.claim(mem, builtin_mod.CURATE_JOB, 1, tapped=True)
    result = asyncio.run(run_job(mem, _curate_job(), 1, job_run_id=job_run_id, tapped=True, loop=SCHEDULER_LOOP))
    assert result.status == "ok"
    assert "The NAS is called wrenlow." in folder.read(folder.MEMORY_FILE)
    assert not store.resolve(folder.PENDING_FILE).exists()
