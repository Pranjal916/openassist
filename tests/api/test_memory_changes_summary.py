"""`GET /memory/changes/summary?since=…`: how many changes the Changes feed lists since a moment."""

from __future__ import annotations

import sqlite3

import pytest

from tests.doubles import fresh_db

SUMMARY = "/api/v1/memory/changes/summary"


@pytest.fixture
def api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from core.api import create_app

    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_MEMORY_DIR", str(tmp_path / "memory"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "test-token-abc")
    monkeypatch.setenv("OPENASSIST_SCHEDULER", "1")
    db = tmp_path / "openassist.db"
    conn = fresh_db(db)
    conn.close()
    client = TestClient(create_app(db))
    client.headers.update({"Authorization": "Bearer test-token-abc"})
    client.db = db
    client.n = 0
    return client


def _write(api, trace: str, *, at: int | None, actor: str = "job:curate", path: str = "memory/2026-11-05.md", reverts: str | None = None) -> None:
    api.n += 1
    conn = sqlite3.connect(api.db)
    conn.execute(
        "INSERT INTO memory_writes (audit_id, ns, path, created_note, sha256_before, sha256_after, bytes_before, bytes_after, trace_id, actor, "
        "diff_path, diff_sha256, audit_path, committed_ms, reverts_audit_id, intent_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (f"a{api.n}", "memory", path, 0, "b", "a", 1, 2, trace, actor, f"d{api.n}.diff", "x", "audit.jsonl", at, reverts, at or 1))
    conn.commit()
    conn.close()


def test_a_change_is_a_trace_that_landed_a_write_whoever_made_it(api):
    _write(api, "curator-run", at=2_000, actor="job:curate")
    _write(api, "curator-run", at=2_100, actor="job:curate")             # two writes of one run are one change
    _write(api, "owner-edit", at=3_000, actor="owner")
    _write(api, "assistant-turn", at=4_000, actor="assistant")
    assert api.get(SUMMARY, params={"since": 1_000}).json() == {"since": 1_000, "changes": 3}


def test_an_undo_a_source_file_a_write_that_never_landed_and_an_earlier_day_are_not_changes(api):
    _write(api, "undo", at=5_000, reverts="a1")
    _write(api, "source", at=5_000, path="sources/mail/x.md")
    _write(api, "refused", at=None)                                       # announced and never committed
    _write(api, "yesterday", at=500)
    _write(api, "today", at=5_000)
    assert api.get(SUMMARY, params={"since": 1_000}).json()["changes"] == 1
    assert api.get(SUMMARY, params={"since": 0}).json()["changes"] == 2


def test_a_trace_counts_by_its_newest_write_the_when_the_feed_gives_its_row(api):
    _write(api, "straddles", at=900)
    _write(api, "straddles", at=1_100)
    assert api.get(SUMMARY, params={"since": 1_000}).json()["changes"] == 1
    assert api.get(SUMMARY, params={"since": 1_200}).json()["changes"] == 0


def test_the_count_is_not_a_page_of_rows(api):
    for i in range(45):          # more than the newest-30 page `/memory/changes` serves by default
        _write(api, f"t{i}", at=10_000 + i, actor="assistant")
    assert api.get(SUMMARY, params={"since": 10_000}).json() == {"since": 10_000, "changes": 45}


def test_it_counts_the_rows_the_feed_lists_for_the_same_moment(api):
    """The two reads agree: with no curator run in the day, the feed's rows since a moment are the summary's count, owner and assistant included."""
    _write(api, "owner-edit", at=3_000, actor="owner", path="MEMORY.md")
    _write(api, "assistant-turn", at=4_000, actor="assistant", path="memory/people/dana.md")
    _write(api, "long-ago", at=100, actor="owner", path="MEMORY.md")
    listed = api.get("/api/v1/memory/changes", params={"limit": 200}).json()
    assert {r["run"] for r in listed} == {"owner-edit", "assistant-turn", "long-ago"}
    assert {r["by"] for r in listed if r["run"] != "long-ago"} == {"you", "assistant"}
    since = 1_000
    assert api.get(SUMMARY, params={"since": since}).json()["changes"] == len([r for r in listed if (r["when"] or 0) >= since]) == 2


def test_since_is_a_whole_number_of_ms_and_left_out_it_is_everything(api):
    _write(api, "r1", at=600)
    assert api.get(SUMMARY).json() == {"since": 0, "changes": 1}
    assert api.get(SUMMARY, params={"since": -1}).status_code == 422
    assert api.get(SUMMARY, params={"since": "noon"}).status_code == 422


def test_a_system_write_that_changed_no_claim_names_the_note_it_wrote(api):
    """Memory › Changes had a row "Memory changed · the system · Revert" with nothing to say what changed."""
    _write(api, "system-one", at=3_000, actor="hostd", path="MEMORY.md")
    _write(api, "system-two", at=4_000, actor="hostd", path="memory/2026-11-05.md")
    _write(api, "system-two", at=4_100, actor="hostd", path="memory/people/dana.md")
    rows = {row["run"]: row for row in api.get("/api/v1/memory/changes").json()}
    assert (rows["system-one"]["by"], rows["system-one"]["what"]) == ("system", "Changed the note MEMORY.md")
    assert rows["system-two"]["what"] == "Changed 2 notes"
