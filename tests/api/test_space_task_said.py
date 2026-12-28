"""A space's Tasks block can say what the task last said: the first of its newest run's output."""

from __future__ import annotations

import sqlite3
from types import SimpleNamespace

import pytest

from core.views import reads
from core.api.v1.spaces_feeds import ConsoleFeeds
from core.spaces.domain.manifest import Feed
from tests.doubles import fresh_db

WORK = SimpleNamespace(name="work")


def job(name: str, trace: str | None, status: str | None) -> dict:
    return {"name": name, "authored": True, "space": "work", "enabled": True, "last_status": status, "last_trace_id": trace, "when": "Every day at 07:00"}


@pytest.fixture
def feeds(tmp_path, monkeypatch):
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    for trace, output, status in [("t-ok", "Three PRs wait on you.\n\nThe backup finished at 03:10.", "ok"), ("t-bad", "Traceback: host unreachable", "failed")]:
        conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, output) VALUES (?, 't', 'work', 'local', 'x', 1, ?, ?)", (trace, status, output))
    conn.commit()
    conn.close()
    monkeypatch.setattr(reads, "schedule_dict", lambda _conn: {"jobs": [job("morning_brief", "t-ok", "ok"), job("nightly", "t-bad", "failed"), job("fresh", None, None)]})
    return ConsoleFeeds(lambda: sqlite3.connect(path))


def test_a_task_that_ran_well_carries_the_first_of_what_it_said(feeds):
    rows = feeds.read(WORK, Feed.TASKS).rows["tasks"]
    assert rows[0]["last_said"] == "Three PRs wait on you."


def test_a_failed_run_and_a_task_that_never_ran_carry_nothing_to_read_as_an_answer(feeds):
    rows = {r["to"]: r for r in feeds.read(WORK, Feed.TASKS).rows["tasks"]}
    assert rows["/tasks/nightly"]["last_said"] == "" and rows["/tasks/fresh"]["last_said"] == ""
