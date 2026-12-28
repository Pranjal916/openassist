"""The trace page is tested against `GET /runs/{id}` as the console sends it."""

from __future__ import annotations

import json
import os
from pathlib import Path

from fastapi.testclient import TestClient

from core.api import create_app
from core.sessions import store as sessions_mod
from tests.doubles import fresh_db, parent_run

FIXTURE = Path(__file__).resolve().parents[2] / "frontend" / "tests" / "fixtures" / "wire" / "run-opened.json"
KEPT = ("trace_id", "task", "raw_prompt", "status", "model", "job", "output", "conversation", "parked", "refused")


def test_the_pages_fixture_is_what_the_console_really_sends(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    session = sessions_mod.create(conn, title="Triage").id
    chat = parent_run(conn, session)
    task = parent_run(conn, None, source="job", job="briefing")
    with conn:
        conn.execute("UPDATE runs SET status = 'ok', output = ?, raw_prompt = 'Check the nightly backups' WHERE trace_id = ?", ("All six jobs are fine.", chat))
        conn.execute("UPDATE runs SET status = 'ok', output = ?, raw_prompt = 'Prune the old snapshots' WHERE trace_id = ?",
                     ("Pruned 3 of 41 snapshots. Nothing else was touched.", task))
    conn.close()
    client = TestClient(create_app(path))

    def sent(trace: str) -> dict:
        body = client.get(f"/api/v1/runs/{trace}").json()
        return {key: body[key] for key in KEPT if key in body}

    shape = {"chat_run": sent(chat), "task_run": sent(task)}
    written = json.dumps(shape, indent=2, sort_keys=True).replace(chat, "t-chat").replace(task, "t-task").replace(session, "s-chat") + "\n"
    if os.environ.get("OA_WRITE_FIXTURES"):
        FIXTURE.write_text(written, encoding="utf-8")

    assert FIXTURE.read_text(encoding="utf-8") == written
    assert shape["task_run"]["conversation"] is None and shape["chat_run"]["conversation"] == {"id": session, "title": "Triage"}
