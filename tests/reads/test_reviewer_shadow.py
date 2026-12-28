"""The reviewer's shadow count. Nothing acts on it."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.views.reads import reviewer_shadow
from tests.doubles import fresh_db


def _card(conn, n, *, rule, tool, verdict, decision, chat="c-auto"):
    conn.execute("INSERT OR IGNORE INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, conversation_id) "
                 "VALUES (?, 'q', 'work', 'cheap', 'chain', 1, 'ok', ?)", (f"t-{n}", chat))
    conn.execute("INSERT INTO approvals (trace_id, span_id, tool, rule, reason, requested_at, decided_at, decision, critic_verdict) "
                 "VALUES (?, ?, ?, ?, 'r', 1, 2, ?, ?)", (f"t-{n}", f"s-{n}", tool, rule, decision, verdict))


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    db = fresh_db(tmp_path / "openassist.db")
    with db:
        for chat, mode in (("c-auto", "auto"), ("c-manual", "manual")):
            db.execute("INSERT INTO sessions (id, created_ms, updated_ms, title, source, attribution, archived, permission_mode) "
                       "VALUES (?, 1, 1, 't', 'api', 'unverified', 0, ?)",
                       (chat, mode))
        _card(db, 1, rule="fetch-url-not-issued", tool="web_fetch", verdict="concur", decision="approved")
        _card(db, 2, rule="fetch-url-not-issued", tool="web_fetch", verdict="concur", decision="denied")
        _card(db, 3, rule="outside-span-asks", tool="spawn", verdict="challenge", decision="denied")
        _card(db, 4, rule="outbound-string-asks", tool="mcp__search__query", verdict="unreviewed", decision="approved")
        _card(db, 5, rule="outside-span-asks", tool="memory_write", verdict="concur", decision="approved")          # not a spawn: not a row
        _card(db, 6, rule="private-data", tool="web_fetch", verdict="concur", decision="approved")                  # wall 6: never the reviewer's
        _card(db, 7, rule="fetch-url-not-issued", tool="web_fetch", verdict="concur", decision="approved", chat="c-manual")
    yield db, tmp_path
    db.close()


def test_the_count_reads_only_the_reviewer_answerable_asks(conn):
    db, _ = conn
    got = reviewer_shadow.count(db)
    assert got["cards"] == 5 and got["in_auto"] == 4
    assert got["would_allow"] == 3, "concur on the three answerable asks, any mode"
    assert got["would_allow_owner_denied"] == 1
    assert got["by_rule"]["fetch-url-not-issued"] == {"cards": 3, "would_allow": 3, "would_allow_owner_denied": 1}
    assert got["ready"] is False, "step 2 waits for 0 disagreements over at least 50 cards"


def test_it_is_ready_only_with_no_disagreement_over_fifty_cards(conn):
    db, _ = conn
    with db:
        db.execute("DELETE FROM approvals")
        for n in range(10, 60):
            _card(db, n, rule="fetch-url-not-issued", tool="web_fetch", verdict="concur", decision="approved")
    assert reviewer_shadow.count(db)["ready"] is True


def test_the_count_is_a_read_route(conn):
    from core.api import create_app

    _db, tmp_path = conn
    api = TestClient(create_app(tmp_path / "openassist.db"))
    got = api.get("/api/v1/reviewer/shadow")
    assert got.status_code == 200 and got.json()["would_allow_owner_denied"] == 1
