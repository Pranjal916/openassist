"""The Automation page's history page and scan cap, and the subagent tree's depth cut, are the policy file's."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from core.db.events import SqliteEventSink
from core.views.reads import schedule as schedule_read
from core.views.reads import subagent_tree
from core.security import rails
from core.types import Caps
from tests.doubles import fresh_db

SHIPPED = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json").read_text())
KEYS = ("schedule_history_limit", "schedule_recent_rows_max", "subagent_tree_depth_max")


def _policy(tmp_path, monkeypatch, **agent) -> None:
    doc = json.loads(json.dumps(SHIPPED))
    for key in KEYS:
        doc["agent"].pop(key, None)
    doc["agent"].update(agent)
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(doc))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(path))
    monkeypatch.setenv("OPENASSIST_POLICY_OVERLAY", str(tmp_path / "no-overlay.json"))
    rails.forget()


@pytest.fixture
def conn(tmp_path):
    handle = fresh_db(tmp_path / "bounds.db")
    yield handle
    handle.close()
    rails.forget()


def _root(conn) -> None:
    SqliteEventSink(conn).start_run("t-root", "look", "work", "cheap", "provider:custom", Caps(),
                                    1_000_000, raw_prompt="look", model="stub-large")


def _runs(conn, n: int, job: str = "curate") -> None:
    for i in range(n):
        conn.execute("INSERT INTO job_runs (job, scheduled_for, status) VALUES (?, ?, 'ok')",
                     (job, i + 1))
    conn.commit()


def test_the_shipped_values_are_pinned():
    assert [SHIPPED["agent"][k] for k in KEYS] == [30, 2000, 6]


def test_the_history_page_is_the_policys_and_is_shipped_with_the_payload(conn, tmp_path, monkeypatch):
    _runs(conn, 9)
    _policy(tmp_path, monkeypatch, schedule_history_limit=4, schedule_recent_rows_max=2000,
            subagent_tree_depth_max=6)
    payload = schedule_read.schedule_dict(conn)
    assert payload["history_limit"] == 4 and len(payload["history"]) == 4
    # Control: an explicit page still wins, and the shipped policy gives the old thirty.
    assert schedule_read.schedule_dict(conn, limit=7)["history_limit"] == 7
    rails.forget()
    monkeypatch.delenv("OPENASSIST_POLICY_PATH")
    assert schedule_read.schedule_dict(conn)["history_limit"] == 30


def test_the_strip_scan_reads_no_more_rows_than_the_policy_allows(conn, tmp_path, monkeypatch):
    _runs(conn, 5)
    _policy(tmp_path, monkeypatch, schedule_history_limit=30, schedule_recent_rows_max=3,
            subagent_tree_depth_max=6)
    assert len(schedule_read._recent_by_job(conn)["curate"]) == 3
    _policy(tmp_path, monkeypatch, schedule_history_limit=30, schedule_recent_rows_max=100,
            subagent_tree_depth_max=6)
    assert len(schedule_read._recent_by_job(conn)["curate"]) == 5


@pytest.mark.parametrize("key", ["schedule_history_limit", "schedule_recent_rows_max"])
@pytest.mark.parametrize("bad", ["missing", 0, -1, True, 1.5, "30", None])
def test_a_missing_or_bad_schedule_bound_refuses_naming_its_key(conn, tmp_path, monkeypatch, key, bad):
    agent = {k: 5 for k in KEYS}
    if bad == "missing":
        agent.pop(key)
    else:
        agent[key] = bad
    _policy(tmp_path, monkeypatch, **agent)
    with pytest.raises(rails.PolicyKeyError, match=f"agent.{key}"):
        schedule_read.schedule_dict(conn)


@pytest.mark.parametrize("bad", ["missing", 0, -1, True, 2.5, "6", None])
def test_a_missing_or_bad_depth_bound_refuses_naming_its_key(conn, tmp_path, monkeypatch, bad):
    agent = {k: 5 for k in KEYS}
    if bad == "missing":
        agent.pop("subagent_tree_depth_max")
    else:
        agent["subagent_tree_depth_max"] = bad
    _policy(tmp_path, monkeypatch, **agent)
    _root(conn)
    with pytest.raises(rails.PolicyKeyError, match="agent.subagent_tree_depth_max"):
        subagent_tree(conn, "t-root")


def test_the_tree_carries_the_depth_it_may_be_drawn_to(conn, tmp_path, monkeypatch):
    _root(conn)
    _policy(tmp_path, monkeypatch, schedule_history_limit=30, schedule_recent_rows_max=2000,
            subagent_tree_depth_max=3)
    assert subagent_tree(conn, "t-root")["depth_max"] == 3


@pytest.mark.parametrize("module", ["core.views.reads.schedule", "core.views.reads.subagents"])
@pytest.mark.parametrize("key", KEYS)
@pytest.mark.parametrize("bad", ["missing", 0])
def test_a_policy_without_a_bound_refuses_at_import_naming_its_key(tmp_path, key, bad, module):
    """The start refuses, not the first request."""
    doc = json.loads(json.dumps(SHIPPED))
    if bad == "missing":
        doc["agent"].pop(key)
    else:
        doc["agent"][key] = bad
    path = tmp_path / "policy.json"
    path.write_text(json.dumps(doc))
    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, "OPENASSIST_POLICY_OVERLAY": str(tmp_path / "no-overlay.json")}

    def run(policy: Path) -> subprocess.CompletedProcess:
        return subprocess.run([sys.executable, "-c", f"import {module}"], cwd=root, text=True,
                              capture_output=True,
                              env={**env, "OPENASSIST_POLICY_PATH": str(policy)})

    refused = run(path)
    assert refused.returncode != 0 and f"agent.{key}" in refused.stderr
    assert run(root / "config" / "policy.json").returncode == 0
