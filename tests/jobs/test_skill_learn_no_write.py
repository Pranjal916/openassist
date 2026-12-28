"""The skill-learn job writes nothing but its own proposal rows."""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pytest

from core.skills import learn as learn_mod
from tests.doubles import fresh_db
from tests.skills.test_skill_draft import GOOD, FakeDrafter
from tests.skills.test_skill_learn import KNOBS, NOW, _repeat

POLICY = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json").read_text())
WRITERS = {"memory_write", "memory_edit_head", "write_file", "delete_note", "move_note", "promote",
           "create_standing_task", "spawn", "request_box_host", "bash", "Bash", "Write", "Edit",
           "load_skill", "join", "ntfy_post", "audit_read"}
OWN = {"proposals"}


def test_the_scope_the_job_holds_names_no_tool_that_writes_and_no_other_job_holds_it():
    job = POLICY["jobs"]["skill-learn"]
    assert not set(POLICY["scopes"][job["scope"]]["tools"]) & WRITERS
    assert "connectors" not in POLICY["scopes"][job["scope"]]
    assert "outbound" not in job and "reads" not in job
    assert [n for n, j in POLICY["jobs"].items() if j["scope"] == job["scope"]] == ["skill-learn"]


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    db = fresh_db(tmp_path / "t.db")
    yield db
    db.close()


def _only_its_own(wrote: list[str]):
    writes = {sqlite3.SQLITE_INSERT, sqlite3.SQLITE_UPDATE, sqlite3.SQLITE_DELETE}

    def authorize(action, table, *_rest):
        if action in writes and table not in OWN:
            wrote.append(table)
            return sqlite3.SQLITE_DENY
        return sqlite3.SQLITE_OK
    return authorize


@pytest.mark.parametrize("drafter", [None, GOOD, {**GOOD, "procedure": "```sh\nrm x\n```"}], ids=["census", "drafted", "refused"])
def test_a_whole_run_writes_to_no_table_but_proposals(conn, drafter):
    _repeat(conn)
    wrote: list[str] = []
    conn.set_authorizer(_only_its_own(wrote))
    try:
        learn_mod.run(conn, "job-trace", knobs=KNOBS, now=NOW, drafter=FakeDrafter(drafter) if drafter else None)
    finally:
        conn.set_authorizer(None)
    assert wrote == [], f"skill-learn tried to write {wrote}"
    assert conn.execute("SELECT COUNT(*) FROM proposals WHERE kind = 'skill'").fetchone()[0] == 1


def test_control_the_authorizer_refuses_a_write_outside_its_table(conn):
    wrote: list[str] = []
    conn.set_authorizer(_only_its_own(wrote))
    try:
        with pytest.raises(sqlite3.DatabaseError):
            conn.execute("INSERT INTO skills (bundle_sha256, name, source, installed_ms, installed_by) "
                         "VALUES ('a', 'b', 'learned', 1, 'owner')")
    finally:
        conn.set_authorizer(None)
    assert wrote == ["skills"]
