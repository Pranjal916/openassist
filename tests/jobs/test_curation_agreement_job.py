"""The weekly agreement job and `openassist memory agreement`: the line, as the job's detail and on stdout."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.cli import memory as memory_cli
from core.jobs import builtin as builtin_mod
from core.jobs.scheduler import schedule as schedule_mod
from tests.doubles import fresh_db


@pytest.fixture
def brain(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    (tmp_path / "audit").mkdir()
    conn = fresh_db(tmp_path / "m.db")
    yield conn
    conn.close()


def test_the_shipped_schedule_runs_the_agreement_weekly_on_a_handler_that_exists():
    jobs = {j.name: j for j in schedule_mod.load_jobs(path="config/schedule.json")}
    job = jobs["curation-agreement"]
    assert (job.every, job.handler, job.allow_cloud) == ("week", "curation-agreement", False)
    assert builtin_mod.handler_for("curation-agreement") is not None


def test_the_job_records_the_line_as_its_outcome_detail(brain):
    job = SimpleNamespace(name="curation-agreement", tier="cheap", task="measure curation")
    outcome = builtin_mod.run_curation_agreement_job(brain, job)
    assert outcome.status == "ok"
    assert outcome.detail.startswith("curation agreement ")
    stored = brain.execute("SELECT output FROM runs WHERE trace_id = ?",
                           (outcome.trace_id,)).fetchone()[0]
    assert stored == outcome.detail


def test_the_cli_prints_the_line_for_the_configured_window_or_for_days(brain, capsys):
    assert memory_cli._memory_agreement(argparse.Namespace(days=None), brain) == 0
    first = capsys.readouterr().out.strip()
    assert first.startswith("curation agreement ") and first.endswith("had evidence for")
    assert memory_cli._memory_agreement(argparse.Namespace(days=30), brain) == 0
    thirty = capsys.readouterr().out.strip()
    assert thirty != first and ".." in thirty


def test_the_cli_refuses_a_window_that_is_not_a_positive_number_of_days(brain, capsys):
    assert memory_cli._memory_agreement(argparse.Namespace(days=0), brain) == 2
    assert "days" in capsys.readouterr().err


def test_neither_the_job_nor_the_module_can_reach_github():
    for name in ("core/memory/app/agreement.py", "core/memory/app/quality.py"):
        text = Path(name).read_text().casefold()
        assert "github" not in text and "urllib" not in text and "requests" not in text
    assert json.loads(Path("config/schedule.json").read_text())
