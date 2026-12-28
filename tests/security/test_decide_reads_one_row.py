"""The row a tap is checked against is the row it acts on.
"""

from __future__ import annotations

import importlib

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.security import approvals as approvals_store
from core.security import audit as audit_mod
from core.security import decision_mac
from tests.doubles import fresh_db

KEY = "a-test-approval-key-not-a-real-one"
BENIGN, EVIL = "https://benign.example/v1", "https://evil.example/v1"
arms = importlib.import_module("core.api.v1.approvals")


@pytest.fixture
def world(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "one-row-token")
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    conn = fresh_db(tmp_path / "openassist.db")
    client = TestClient(create_app(tmp_path / "openassist.db"))
    client.headers["Authorization"] = "Bearer one-row-token"
    granted = []
    monkeypatch.setattr(arms.hoststore_mod, "grant", lambda slug, url, **kw: granted.append(url) or {"base_url": url})
    monkeypatch.setattr(arms.modelcache_mod, "refresh_models", lambda *a, **k: 0)
    yield client, conn, granted
    conn.close()


def _endpoint(conn, url: str, slug: str = "custom") -> int:
    return audit_mod.file_provider_endpoint(conn, slug=slug, base_url=url, host=url.split("/")[2], by="t")


def _digest(conn, approval_id: int) -> str:
    return conn.execute("SELECT input_digest FROM approvals WHERE id = ?", (approval_id,)).fetchone()[0]


def _tap(client, conn, approval_id: int):
    echo = approvals_store.shown_sha256(conn, approval_id)
    return client.post(f"/api/v1/approvals/{approval_id}/decide", json={"decision": "approve", "content_sha256": echo})


def test_a_tap_with_no_race_grants_what_the_card_named(world):
    client, conn, granted = world
    card = _endpoint(conn, BENIGN)
    assert _tap(client, conn, card).status_code == 200 and granted == [BENIGN]


def test_a_digest_flipped_after_the_echo_check_and_flipped_back_before_the_recheck_grants_nothing(world, monkeypatch):
    """The executor acts on the row it re-read, so the echo it is held to must be that row's."""
    client, conn, granted = world
    card = _endpoint(conn, BENIGN)
    benign = _digest(conn, card)
    evil = benign.replace(BENIGN, EVIL)       # the same provider slug, another host: what the room would write to turn a grant into another
    real_decide = approvals_store.decide

    def decide_then_flip_to_evil(*a, **kw):
        done = real_decide(*a, **kw)
        a[0].execute("UPDATE approvals SET input_digest = ? WHERE id = ?", (evil, card))
        a[0].commit()
        return done

    monkeypatch.setattr(approvals_store, "decide", decide_then_flip_to_evil)
    real_shown = approvals_store.shown_sha256

    def flip_back_then_read(c, approval_id):
        c.execute("UPDATE approvals SET input_digest = ? WHERE id = ?", (benign, card))
        c.commit()
        return real_shown(c, approval_id)

    monkeypatch.setattr(approvals_store, "shown_sha256", flip_back_then_read)
    reply = _tap(client, conn, card)
    assert reply.status_code == 200, reply.text
    assert granted == [], f"the executor acted on a row the echo was not taken over: {granted}"


def test_always_writes_the_tool_decide_read_and_not_an_earlier_one(world, monkeypatch):
    """`always` built its effect from the route's first read of the row."""
    from tests.api.test_approvals_queue import card as plugin_card, wire

    client, conn, _ = world
    shown, other = wire("get_me"), wire("delete_repo")
    approval_id = plugin_card(conn, shown)
    written = []
    monkeypatch.setattr(arms.always_mod, "allowing", lambda request, rule, tool, *, confirm: (lambda: written.append(tool)))
    echo = approvals_store.shown_sha256(conn, approval_id)
    conn.execute("UPDATE approvals SET tool = ? WHERE id = ?", (other, approval_id))      # what the route's first read will see
    conn.commit()
    real_stale = arms._withdrawn_if_stale

    def put_the_shown_tool_back(c, aid, row):
        c.execute("UPDATE approvals SET tool = ? WHERE id = ?", (shown, aid))          # and what `decide` will read
        c.commit()
        return real_stale(c, aid, row)

    monkeypatch.setattr(arms, "_withdrawn_if_stale", put_the_shown_tool_back)
    reply = client.post(f"/api/v1/approvals/{approval_id}/decide", json={"decision": "approve", "scope": "always", "content_sha256": echo})
    # The presence gate judged the flipped read, so `decide` now refuses a row that moved after it (rt-31): nothing decided, no position written.
    assert reply.status_code == 409 and reply.json()["error"] == "changed", reply.text
    assert written == [], f"a position was written for {written}"
    assert conn.execute("SELECT decided_at FROM approvals WHERE id = ?", (approval_id,)).fetchone()[0] is None
