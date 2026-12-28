"""`GET /approvals?state=history` — keyset pagination, the program's first instance of the house list conventions."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db
from core.types import now_ms

TOKEN = "history-page-test-token"


@pytest.fixture
def wired(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    client = TestClient(create_app(db_path))
    yield client, conn
    conn.close()


_seed_calls = 0


def _seed_decided(conn, n: int, *, base_ms: int | None = None) -> list[int]:
    """`n` already-decided approvals, oldest first."""
    global _seed_calls
    _seed_calls += 1
    call = _seed_calls
    base = base_ms if base_ms is not None else now_ms() - n - 1000
    ids = []
    for i in range(n):
        trace = f"trace-hist-{call}-{i}"
        conn.execute(
            "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
            "VALUES (?,?,?,?,?,?,?)",
            (trace, "a task", "work", "cheap", "claude_code", base + i, "ok"))
        cur = conn.execute(
            "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, "
            "requested_at, decided_at, decision, decided_by, decided_via) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (trace, f"span-hist-{call}-{i}", "work", "Bash", "irreversible-needs-approval",
             "irreversible", base + i, base + i, "approved", "token:seed@test", "single"))
        ids.append(int(cur.lastrowid))
    conn.commit()
    return ids


def test_history_envelope_shape(wired):
    client, conn = wired
    _seed_decided(conn, 3)
    resp = client.get("/api/v1/approvals?state=history")
    assert resp.status_code == 200
    body = resp.json()
    assert set(body) == {"items", "total", "limit", "cursor"}
    assert body["total"] == 3
    assert body["limit"] == 50
    assert body["cursor"] is None, "fewer rows than the limit — no next page"
    assert len(body["items"]) == 3


def test_page_to_the_end_of_150_seeded_rows_no_duplicates_no_skips(wired):
    """Seed 150 decided approvals, page with `limit=50`, and land on every id exactly once."""
    client, conn = wired
    ids = _seed_decided(conn, 150)

    seen: list[int] = []
    cursor = None
    pages = 0
    while True:
        pages += 1
        assert pages <= 10, "paging did not terminate — cursor is not converging"
        params = {"state": "history", "limit": 50}
        if cursor:
            params["cursor"] = cursor
        resp = client.get("/api/v1/approvals", params=params)
        assert resp.status_code == 200
        body = resp.json()
        assert body["total"] == 150
        assert len(body["items"]) <= 50
        seen.extend(item["id"] for item in body["items"])
        cursor = body["cursor"]
        if cursor is None:
            break

    assert pages == 3, f"150 rows at 50/page should take exactly 3 pages, took {pages}"
    assert len(seen) == len(set(seen)) == 150, "a page repeated or dropped a row"
    assert set(seen) == set(ids)
    # Newest first, and stable across the whole walk — the DESC keyset promise.
    assert seen == sorted(seen, reverse=True)


def test_no_drift_when_a_decision_lands_mid_paging(wired):
    """The keyset promise, pinned directly: fetch page 1, have a NEW decision land."""
    client, conn = wired
    ids = _seed_decided(conn, 60, base_ms=now_ms() - 10_000)

    page1 = client.get("/api/v1/approvals", params={"state": "history", "limit": 50}).json()
    assert page1["total"] == 60
    assert len(page1["items"]) == 50
    cursor = page1["cursor"]
    assert cursor is not None

    # A decision "lands mid-paging" — newer than everything seeded so far, so it belongs
    # BEFORE page 1 in the newest-first order, not between page 1 and page 2.
    new_ids = _seed_decided(conn, 5, base_ms=now_ms() + 1000)

    page2 = client.get(
        "/api/v1/approvals", params={"state": "history", "limit": 50, "cursor": cursor}
    ).json()
    assert page2["total"] == 65, "the new rows count toward total"
    page2_ids = {item["id"] for item in page2["items"]}
    assert page2_ids == set(ids) - set(item["id"] for item in page1["items"]), (
        "page 2 must be exactly 'the original 60 minus what page 1 already showed' — the "
        "5 rows that landed after page 1 was fetched must not appear here, and none of "
        "page 1's rows may repeat")
    assert not (page2_ids & set(new_ids)), "a row newer than the cursor leaked onto page 2"
    assert page2["cursor"] is None


def test_bad_cursor_is_a_400_not_a_500_or_a_silent_restart(wired):
    client, conn = wired
    _seed_decided(conn, 3)
    resp = client.get("/api/v1/approvals",
                      params={"state": "history", "cursor": "not a real cursor!!"})
    assert resp.status_code == 400
    assert resp.json()["error"] == "bad_cursor"


def test_limit_is_bounded_by_fastapi_query(wired):
    client, conn = wired
    _seed_decided(conn, 3)
    over = client.get("/api/v1/approvals", params={"state": "history", "limit": 101})
    assert over.status_code == 422
    zero = client.get("/api/v1/approvals", params={"state": "history", "limit": 0})
    assert zero.status_code == 422


def test_include_alias_still_collapses_into_state(wired):
    """Params named after columns: `?include=` survives only as an alias on /approvals."""
    client, conn = wired
    _seed_decided(conn, 2)
    via_include = client.get("/api/v1/approvals", params={"include": "history"})
    assert via_include.status_code == 200
    assert set(via_include.json()) == {"items", "total", "limit", "cursor"}

    # `state` wins when both are given.
    both = client.get("/api/v1/approvals", params={"include": "history", "state": "pending"})
    assert isinstance(both.json(), list), "state=pending must win over include=history"


def test_pending_queue_state_is_unpaginated_bare_array_still(wired):
    """The pagination instance is `state=history` ONLY (the instance schedule says "on history")."""
    client, conn = wired
    resp = client.get("/api/v1/approvals")
    assert resp.status_code == 200
    assert isinstance(resp.json(), list)


def test_decided_rows_carry_the_composed_sentence_risk_and_chip(wired):
    """One endpoint, one row shape."""
    client, conn = wired
    _seed_decided(conn, 1)

    resp = client.get("/api/v1/approvals", params={"state": "history"})
    assert resp.status_code == 200
    row = resp.json()["items"][0]
    assert row["sentence"], "the raw rule id must never be what a decided row leads with"
    assert "irreversible-needs-approval" not in row["sentence"]
    assert row["sentence_source"] in ("action", "fallback")
    assert row["risk"] == "irreversible"

    # Same wire shape as the queue's own rows for the fields both now carry.
    q_conn = conn
    q_conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        ("trace-hist-parity", "a task", "work", "cheap", "claude_code", now_ms(),
         "needs_approval"))
    q_conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at) "
        "VALUES (?,?,?,?,?,?,?)",
        ("trace-hist-parity", "span-hist-parity", "work", "Bash",
         "irreversible-needs-approval", "irreversible", now_ms()))
    q_conn.commit()
    pending = client.get("/api/v1/approvals").json()
    pending_row = next(r for r in pending if r["trace_id"] == "trace-hist-parity")
    assert pending_row["risk"] == row["risk"]


def test_decided_rows_carry_decided_reason(wired):
    """Migration 055, returned on the history read — the reason typed into a deny."""
    client, conn = wired
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?)",
        ("trace-hist-reason", "a task", "work", "cheap", "claude_code", now_ms(), "ok"))
    conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "decided_at, decision, decided_by, decided_via, decided_reason) "
        "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
        ("trace-hist-reason", "span-hist-reason", "work", "Bash",
         "irreversible-needs-approval", "irreversible", now_ms(), now_ms(), "denied",
         "token:seed@test", "single", "handled it myself"))
    conn.commit()

    resp = client.get("/api/v1/approvals", params={"state": "history"})
    row = next(r for r in resp.json()["items"] if r["trace_id"] == "trace-hist-reason")
    assert row["decided_reason"] == "handled it myself"


def test_decided_reason_is_none_when_not_given(wired):
    client, conn = wired
    _seed_decided(conn, 1)
    resp = client.get("/api/v1/approvals", params={"state": "history"})
    row = resp.json()["items"][0]
    assert row["decided_reason"] is None


def test_an_empty_cursor_is_a_400_not_a_silent_restart(wired):
    """`?cursor=` (an empty string) used to be treated as `if cursor:` False and silently restart the walk from
    page 1 — indistinguishable from an empty history to a client that made a typo pasting the token back."""
    client, conn = wired
    _seed_decided(conn, 3)
    resp = client.get("/api/v1/approvals", params={"state": "history", "cursor": ""})
    assert resp.status_code == 400
    assert resp.json()["error"] == "bad_cursor"


def test_no_cursor_at_all_still_returns_page_one(wired):
    """The other half of the same fix: omitting `cursor` ENTIRELY."""
    client, conn = wired
    _seed_decided(conn, 3)
    resp = client.get("/api/v1/approvals", params={"state": "history"})
    assert resp.status_code == 200
    assert len(resp.json()["items"]) == 3


def test_state_all_honours_the_limit_param_for_its_decided_slice(wired):
    """`?state=all` used to hard-cap its embedded decided slice at a SECOND."""
    client, conn = wired
    _seed_decided(conn, 20)

    resp = client.get("/api/v1/approvals", params={"state": "all", "limit": 5})
    assert resp.status_code == 200
    rows = resp.json()
    decided = [r for r in rows if r.get("decision")]
    assert len(decided) == 5, f'expected exactly 5 decided rows honouring limit=5, got {len(decided)}'


def test_state_all_default_limit_still_returns_a_useful_page(wired):
    """No `?limit=` given: the route's own default (50) applies, same as every other read of this route."""
    client, conn = wired
    _seed_decided(conn, 80)

    resp = client.get("/api/v1/approvals", params={"state": "all"})
    assert resp.status_code == 200
    decided = [r for r in resp.json() if r.get("decision")]
    assert len(decided) == 50


def test_the_cursor_helpers_hold_their_documented_properties_at_the_unit_level():
    """The route-level pins above prove the 400s."""
    from core.api.v1.approvals import _decode_cursor, _encode_cursor

    assert _decode_cursor("") is None
    assert _decode_cursor("garbage!!") is None
    token = _encode_cursor(1787600000000, 42)
    assert _decode_cursor(token) == (1787600000000, 42)
