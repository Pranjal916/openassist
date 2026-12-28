"""The password that signs in is the password that allows a card."""

from __future__ import annotations

import socket

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.api.door import PRESENCE_FIELD
from core.api.v1 import account as account_route
from core.clients import cell as cell_client
from core.security import account as account_mod
from core.types import now_ms
from tests.doubles import shown

ORIGIN = {"Origin": "http://testserver"}


@pytest.fixture(autouse=True)
def _fresh_account_state(monkeypatch, tmp_path):
    monkeypatch.setenv("OPENASSIST_VAULT_DIR", str(tmp_path / "vault"))
    account_mod.forget_the_cached_salt()
    account_route.forget_every_lockout()
    monkeypatch.setenv(account_route.ROOM_FACING_HOSTS_ENV, "console")
    monkeypatch.setenv(account_route.ROOM_HOSTS_ENV, "agent")
    monkeypatch.setenv(cell_client.CELL_URL_ENV, "http://agent:8081")
    monkeypatch.setattr(socket, "getaddrinfo", lambda *a, **k: [(0, 0, 0, "", ("10.9.9.9", 0))])
    account_route.forget_the_rooms_addresses()
    yield
    account_mod.forget_the_cached_salt()
    account_route.forget_every_lockout()
    account_route.forget_the_rooms_addresses()


@pytest.fixture
def door(db_conn, credentials_process):
    return TestClient(create_app(None, trusted_hosts={"console"}))


def _page_sign_in(door, username: str, password: str, *, typed_username: str | None = None) -> TestClient:
    """Make the account on the first-run form, then sign in on the sign-in form, as a browser posts both: form fields, no bearer."""
    made = door.post("/api/v1/setup", data={"username": username, "password": password, "confirm": password},
                     headers={**ORIGIN, "Authorization": ""}, follow_redirects=False)
    assert made.status_code in (200, 303), made.text
    door.cookies.clear()
    signed = door.post("/api/v1/login", data={"username": typed_username or username, "password": password},
                       headers={**ORIGIN, "Authorization": ""}, follow_redirects=False)
    assert signed.status_code == 303, signed.text
    browser = TestClient(door.app, cookies=signed.cookies)
    browser.headers.pop("Authorization", None)
    return browser


def _held_card(conn, trace_id: str, *, parent: str | None = None) -> int:
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, parent_trace_id) VALUES (?,?,?,?,?,?,?,?)",
                 (trace_id, "a task", "work", "hard", "claude_code", now_ms(), "ok", parent))
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest) VALUES (?,?,?,?,?,?,?,?)",
        (trace_id, f"toolu_{trace_id[-6:]}", "work", "Bash", "irreversible-needs-approval", "irreversible", now_ms(),
         "git push --force origin main"))
    conn.commit()
    return int(cur.lastrowid)


def _allow(browser, approval_id: int, **extra):
    return browser.post(f"/api/v1/approvals/{approval_id}/decide", headers={**ORIGIN, "Authorization": ""},
                        json={"content_sha256": shown(browser, approval_id), "approve": True, **extra})


def _decision(conn, approval_id: int):
    return conn.execute("SELECT decision FROM approvals WHERE id = ?", (approval_id,)).fetchone()["decision"]


#: Spaces at both ends, a form's own `+` `&` `%`, and characters outside Latin-1: everything a sign-in form encodes and JSON does not.
PASSWORD = "  plus+and&amp=percent%25 pässwörd-密码  "


@pytest.mark.parametrize("field", ["password", PRESENCE_FIELD])
def test_the_password_that_signs_in_on_the_page_allows_a_childs_card(door, db_conn, field):
    """Signed in on the sign-in PAGE (a form post, the username typed with spaces)."""
    browser = _page_sign_in(door, "robin", PASSWORD, typed_username="  robin ")
    _held_card(db_conn, "trace-parity-parent")
    child = _held_card(db_conn, "trace-parity-child", parent="trace-parity-parent")
    answer = _allow(browser, child, **{field: PASSWORD})
    assert answer.status_code == 200, answer.text
    assert _decision(db_conn, child) == "approved"
