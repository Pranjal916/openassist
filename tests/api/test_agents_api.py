"""`/api/v1/agents` is read-only: the screen shows the principals and has no lever on them."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db
from core.db import migrate as migrations

pytestmark = pytest.mark.filterwarnings("ignore::DeprecationWarning")

TABLES = ("events", "runs", "job_runs", "approvals", "settings")


def _counts(path) -> dict[str, int]:
    conn = migrations.connect(path)
    try:
        return {t: conn.execute(f"SELECT COUNT(*) FROM {t}").fetchone()[0] for t in TABLES}
    finally:
        conn.close()


@pytest.fixture
def db(tmp_path):
    path = tmp_path / "agents.db"
    conn = fresh_db(path)
    conn.execute("INSERT INTO job_runs (job, scheduled_for, status) VALUES ('curate', 1, 'ok')")
    conn.commit()
    conn.close()
    return path


@pytest.mark.parametrize("verb", ["post", "put", "patch", "delete"])
def test_no_verb_but_get_reaches_an_agent(db, verb):
    client = TestClient(create_app(db))
    before = _counts(db)

    for path in ("/api/v1/agents", "/api/v1/agents/curator"):
        res = getattr(client, verb)(path)
        assert res.status_code in (404, 405), (verb, path, res.status_code)
    assert getattr(client, verb)("/api/v1/agents").status_code == 405
    assert _counts(db) == before, "a refused write must not have moved a row"


def test_get_answers_the_roster_the_screen_draws(db):
    body = TestClient(create_app(db)).get("/api/v1/agents").json()

    assert body["count"] == len(body["principals"]) >= 1
    assert {"name", "title", "tier", "state", "reaches", "last_run", "tokens_today"} <= set(
        body["principals"][0])
    assert body["tiers"]["T0"] == "you"
    assert set(body["door"]) == {"routes", "decisions_today", "chain"}
    curator = next(p for p in body["principals"] if p["name"] == "curator")
    assert curator["last_run"]["status"] == "ok"
