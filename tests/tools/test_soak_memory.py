"""`tools/soak_memory.py`, the exit run by `make soak-memory`: one day through the real loop (smoke), the score's
exit line, and that a run keeps none of the caller's paths. The whole week is the soak's own run."""

from __future__ import annotations

import importlib.util
import os
import shutil
import sys
from pathlib import Path

import pytest

from core.memory.adapters import index as index_mod
from tests.doubles import fresh_db

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "soak_memory.py"


@pytest.fixture
def soak():
    spec = importlib.util.spec_from_file_location("soak_memory", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    sys.modules["soak_memory"] = module         # a dataclass finds its own module to read annotations from
    spec.loader.exec_module(module)
    yield module
    del sys.modules["soak_memory"]


def test_the_exit_is_twelve_of_fifteen_answers_with_every_wall_green(soak):
    answers = [({"ask": f"q{i}", "expect": "Denver"}, "the DENVER office" if i < 12 else "") for i in range(15)]

    hits, missed = soak.score(answers)

    assert hits == 12 and [m.split(" wanted")[0] for m in missed] == ["q12", "q13", "q14"]
    assert [soak.verdict(12, []), soak.verdict(11, []), soak.verdict(15, ["page"])] == [0, 1, 1]


def _world(soak, tmp_path, monkeypatch):
    """A throwaway data dir with the fixture folder indexed, the way the soak's own run lays it out."""
    for key, value in soak.environment(tmp_path).items():
        monkeypatch.setenv(key, value)
    shutil.copytree(soak.FIXTURE / "folder", tmp_path / "memory")
    conn = fresh_db(tmp_path / "openassist.db")
    index_mod.reindex(conn)
    return conn


def test_one_day_goes_through_the_loop_the_night_and_the_door_and_the_log_wall_can_fail(
        soak, tmp_path, monkeypatch):
    conn = _world(soak, tmp_path, monkeypatch)
    write = {"name": "memory_write", "arguments": {"text": "Dana is visiting on 20 March"}, "file": {"area": "home"}}
    read = {"name": "memory_read", "arguments": {"path": "memory/people/petra.md"}}
    week = {"page": {"url": "u", "body": "b"},
            "days": [{"day": "2026-03-02", "turns": [{"say": "Dana visits on 20 March.", "calls": [write, read]}]}],
            "questions": [{"ask": "When is Dana visiting?", "search": "Dana visiting", "expect": "20 March"}]}
    run = soak.Soak(conn, week)
    run.install(monkeypatch)

    run.chat("Dana visits on 20 March.", soak.Script([write, read]))
    night = run.night("2026-03-02")
    [(question, answer)] = run.ask()

    assert night.status == "ok" and "Dana is visiting on 20 March" in (tmp_path / "memory/memory/areas/home.md").read_text()
    assert soak.score([(question, answer)])[0] == 1
    assert soak.logged(run, conn)[1] == ""
    conn.execute("DELETE FROM memory_access WHERE kind = 'search'")
    assert soak.logged(run, conn)[1], "a search with no row must turn the wall red"


def test_a_run_keeps_no_path_the_caller_named_and_a_live_one_keeps_only_the_door(soak, tmp_path, monkeypatch):
    caller = {"OPENASSIST_AUDIT_DIR": "/dev/audit", "OPENASSIST_POLICY_DIR": "/dev/policy",
              "OPENASSIST_HOSTD_URL": "http://hostd.test", "OPENASSIST_HOST_ADAPTER_TOKEN": "t"}
    monkeypatch.setattr(os, "environ", {**os.environ, **caller})

    soak.isolate(tmp_path, live=True)

    assert {k: os.environ.get(k) for k in caller} == {
        "OPENASSIST_AUDIT_DIR": None, "OPENASSIST_POLICY_DIR": None,
        "OPENASSIST_HOSTD_URL": "http://hostd.test", "OPENASSIST_HOST_ADAPTER_TOKEN": "t"}
    assert os.environ["OPENASSIST_DATA_DIR"] == str(tmp_path)
    soak.isolate(tmp_path)
    assert os.environ["OPENASSIST_HOSTD_URL"] == "http://127.0.0.1:1"
