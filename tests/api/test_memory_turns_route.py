"""`GET /memory/turns` and `/memory/turns/{run}`."""

from __future__ import annotations

import json

import pytest

from tests.doubles import fresh_db

TOKEN = "test-token-abc"
ITEMS = [
    {"path": "MEMORY.md", "line_no": 0, "claim": "", "bytes": 400, "reason": "head"},
    {"path": "memory/2026-11-05.md", "line_no": 3, "claim": "backup is a 4 TB pool", "bytes": 120,
     "score": -4.0, "reason": "hit", "terms": ["backup"]},
    {"path": "memory/2026-11-04.md", "line_no": 2, "claim": "Lives in a small flat", "bytes": 80,
     "score": -1.0, "reason": "hit", "lineage": "outside"},
    {"path": "memory/areas/home.md", "line_no": 5, "claim": "Printer in May", "bytes": 60, "reason": "pinned"},
]


@pytest.fixture
def api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app
    from core.db import migrate as migrations

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    db = tmp_path / "openassist.db"
    fresh_db(db).close()
    conn = migrations.connect(db)
    conn.execute("INSERT INTO sessions (id, created_ms, updated_ms, title, attribution) "
                 "VALUES ('s1', 1, 1, 'Morning triage', 'unverified')")
    for n, (trace, used) in enumerate([("r1", ITEMS), ("r2", ITEMS[:1]), ("r3", None), ("r4", [])], start=1):
        conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, "
                     "conversation_id, memory_used) VALUES (?, 't', 'memory', 'local', 'x', ?, 'ok', 's1', ?)",
                     (trace, n * 1000, json.dumps(used) if used is not None else None))
    conn.commit()
    conn.close()
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    return client


def test_only_the_runs_that_were_handed_memory_are_listed_newest_first_with_their_turn_number(api):
    turns = api.get("/api/v1/memory/turns").json()["turns"]
    assert [(t["run"], t["title"], t["turn"], t["session"], t["items"]) for t in turns] == [
        ("r2", "Morning triage", 2, "s1", 1), ("r1", "Morning triage", 1, "s1", 4)]
    assert turns[1]["tokens"] == 165          # 660 bytes at four to a token


def test_one_turn_shows_what_it_was_handed_the_budget_and_how_well_each_matched(api):
    turn = api.get("/api/v1/memory/turns/r1").json()
    assert (turn["title"], turn["turn"], turn["session"]) == ("Morning triage", 1, "s1")
    assert (turn["used"], turn["always"], turn["matched"]) == (165, 115, 50)
    assert turn["cap"] == 1536                # memory.digest_bytes 6144 at four to a token
    kinds = [(i["kind"], i["label"], i["match"]) for i in turn["items"]]
    assert kinds == [("note", "", None), ("claim", "", 1.0), ("claim", "outside", 0.25), ("pinned", "", None)]
    assert turn["items"][1]["text"] == "backup is a 4 TB pool"
    assert turn["posture"] == {"memory": False, "internet": False}


def test_a_run_that_does_not_exist_is_a_404_and_one_that_was_handed_nothing_is_empty(api):
    assert api.get("/api/v1/memory/turns/nope").status_code == 404
    empty = api.get("/api/v1/memory/turns/r4").json()
    assert (empty["used"], empty["items"]) == (0, [])


def test_the_list_pages_by_the_start_of_the_last_turn_it_gave(api):
    first = api.get("/api/v1/memory/turns", params={"limit": 1}).json()
    assert [t["run"] for t in first["turns"]] == ["r2"] and first["next"] == "2000:r2"
    rest = api.get("/api/v1/memory/turns", params={"limit": 1, "before": first["next"]}).json()
    assert [t["run"] for t in rest["turns"]] == ["r1"] and rest["next"] is None


def test_two_runs_that_began_in_one_millisecond_are_each_listed_once_across_a_page_edge(api, tmp_path):
    import sqlite3

    conn = sqlite3.connect(tmp_path / "openassist.db")
    for trace in ("r5", "r6"):
        conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, conversation_id, memory_used) "
                     "VALUES (?, 't', 'memory', 'local', 'x', 9000, 'ok', 's1', ?)", (trace, json.dumps(ITEMS[:1])))
    conn.commit()
    conn.close()
    seen, cursor = [], ""
    while True:
        page = api.get("/api/v1/memory/turns", params={"limit": 1, "before": cursor}).json()
        seen += [t["run"] for t in page["turns"]]
        if page["next"] is None:
            break
        cursor = page["next"]
    assert seen == ["r6", "r5", "r2", "r1"]
    assert api.get("/api/v1/memory/turns", params={"before": "nonsense"}).status_code == 400
