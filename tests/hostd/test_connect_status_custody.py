"""A connector status poll writes no vault custody row; a real read of the secret still writes its one.

`GET /v1/connect/status` is polled by the connector screen, the scheduler (every
`CONNECTIONS_TTL_MS`) and the CLI. It used to open every connector's sealed entry, and each
vendor's pasted OAuth client, through the audited `get` on every call, so a stack that nobody
was using grew its custody trail by about 1,600 rows an hour, each saying somebody looked at a
page. The trail's job is to record a credential being handed over; a poll hands nothing over.

Driven through a real in-process hostd with a real store on a temp filesystem, as
`test_hostd_vault_audit_rows.py` does. Every wall below sits beside its control: the same
vault, read for real, still leaves exactly its row.
"""

from __future__ import annotations

import json
import threading
import time

import pytest
from fastapi.testclient import TestClient

from core.security import vault, vault_audit
from hostd import server
from hostd.routes import connectors as connectors_mod

TOKEN = "connect-status-custody-token-not-a-real-secret"
REFRESH = "1//refresh-VALUE-THAT-MUST-NEVER-LEAVE"
CLIENT_SECRET = "client-secret-VALUE-THAT-MUST-NEVER-LEAVE"
POLLS = 100
#: The sealed entries this file stores: google's token and Google's pasted client.
HELD = 2

pytestmark = pytest.mark.anonymous   # each request below carries the bearer it means to


@pytest.fixture
def client(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.delenv("OPENASSIST_VAULT_PASSPHRASE", raising=False)
    vault.named("", "", "")
    yield TestClient(server.create_app(token=TOKEN, engine_token="engine-token-not-a-real-secret"),
                     raise_server_exceptions=False)
    vault.named("", "", "")


def auth() -> dict:
    return {"Authorization": f"Bearer {TOKEN}"}


def _connect(account: str = "owner@example.test") -> dict:
    """Gmail connected and Google's client pasted, as the consent callback and the setup card leave them."""
    bundle = {"refresh_token": REFRESH, "access_token": "ya29.VALUE-THAT-MUST-NEVER-LEAVE",
              "expires_at": time.time() + 3600,
              # What the consent now asks for; a read-only grant also carries `reconnect` (test_connector_scopes.py).
              "scopes": ["https://www.googleapis.com/auth/gmail.readonly",
                         "https://www.googleapis.com/auth/gmail.compose",
                         "https://www.googleapis.com/auth/gmail.send",
                         "https://www.googleapis.com/auth/calendar.readonly"],
              "connected_ms": 1787000000000, "account": account}
    connectors_mod.store_token("google", bundle)
    connectors_mod.put_client("google", client_id="cid.apps.googleusercontent.com",
                              client_secret=CLIENT_SECRET)
    return bundle


def _lines() -> int:
    return vault_audit.trail_head()["lines"]


def _rows_since(lines: int) -> list[dict]:
    return [r for r in vault_audit.audit_trail(1_000_000) if "action" in r][lines:]


def _poll(client, times: int = 1) -> dict:
    for _ in range(times):
        answer = client.get("/v1/connect/status", headers=auth())
        assert answer.status_code == 200, answer.text
    return answer.json()["connectors"]


def test_a_hundred_status_polls_write_no_custody_row_and_a_real_read_still_writes_its_one(client):
    bundle = _connect()

    # The first poll of a process may open each sealed entry once: that is the state being
    # learned, not a poll being recorded. After that the entries have not changed.
    before = _lines()
    seen = _poll(client, POLLS)
    assert _lines() - before <= HELD, (
        f"{POLLS} status polls wrote {_lines() - before} custody rows; the most a poll may "
        f"cost is one open per entry that changed ({HELD} are stored)")
    settled = _lines()
    _poll(client, POLLS)
    assert _lines() == settled, f"{POLLS} more polls of an unchanged vault wrote custody rows"

    # And the poll still answers, from the sealed entry, without a value in it.
    assert seen["google"] == {
        "connected": True, "connected_ms": bundle["connected_ms"], "scopes": bundle["scopes"],
        "account": "owner@example.test", "client_configured": True}
    blob = json.dumps(seen)
    assert REFRESH not in blob and CLIENT_SECRET not in blob and "ya29" not in blob

    # CONTROL: a real read of the secret leaves exactly its row, as it always did...
    assert connectors_mod.read_token("google") == bundle
    (row,) = _rows_since(settled)
    assert (row["action"], row["mount"], row["path"], row["outcome"]) == (
        "get", "openassist.connector", "google", "ok")
    # ...and reading it is not a change, so the next polls still write nothing.
    _poll(client, 10)
    assert _lines() == settled + 1


def test_a_change_in_the_vault_shows_on_the_next_poll_and_costs_one_row_however_many_polls_follow(client):
    _connect()
    _poll(client, 5)

    _connect(account="someone-else@example.test")          # a reconnect: a new sealed entry
    before = _lines()
    seen = _poll(client, 20)
    assert seen["google"]["account"] == "someone-else@example.test", "a poll served a stale answer"
    assert _lines() - before == HELD, (
        "a reconnect changed two sealed entries, and each is opened once to learn it")
    assert {r["path"] for r in _rows_since(before)} == {"google", "oauth-client.google"}


def test_a_revoked_connector_reads_as_not_connected_and_costs_no_row_at_all(client):
    _connect()
    assert _poll(client)["google"]["connected"] is True
    assert connectors_mod.forget_token("google") is True

    before = _lines()
    seen = _poll(client, POLLS)
    assert seen["google"] == {"connected": False, "client_configured": True}
    assert _lines() == before, "a revoked entry holds nothing to open, so a poll of it writes nothing"


def test_a_process_that_has_just_started_opens_each_entry_once_and_no_more(client, monkeypatch):
    _connect()
    _poll(client, 3)

    monkeypatch.setattr(connectors_mod, "_OPENED", {}, raising=False)      # hostd restarted
    before = _lines()
    _poll(client, POLLS)
    assert _lines() - before <= HELD


def test_an_entry_that_will_not_open_is_recorded_once_not_once_per_poll(client, tmp_path):
    """A damaged entry reads as not connected, and the one `refused` row is its fault being
    recorded. Repairing it is a change, so the poll after reads it for real again."""
    _connect()
    _poll(client)
    entry = tmp_path / "vault" / "openassist.connector" / "google.json"
    sound = entry.read_text(encoding="utf-8")
    record = json.loads(sound)
    record["data"]["ct"] = record["data"]["ct"][::-1]
    entry.write_text(json.dumps(record), encoding="utf-8")

    before = _lines()
    seen = _poll(client, POLLS)
    assert seen["google"]["connected"] is False
    assert [(r["action"], r["path"], r["outcome"]) for r in _rows_since(before)] == [
        ("get", "google", "refused")]

    entry.write_text(sound, encoding="utf-8")
    assert _poll(client)["google"]["connected"] is True


def test_a_poll_that_must_open_an_entry_still_fails_closed_when_the_log_is_down(client, monkeypatch):
    """The open keeps the rule every open keeps: no row, no answer. What a poll no longer does is
    need the log when it has nothing to open, and nothing is remembered from a refused open."""
    from pathlib import Path

    _connect()
    first = _poll(client)

    real = vault_audit.audit_path
    monkeypatch.setattr(vault_audit, "audit_path", lambda: Path("/nonexistent-root/vault.jsonl"))
    assert _poll(client) == first, "an unchanged vault needs no row, so a poll needs no log"

    monkeypatch.setattr(connectors_mod, "_OPENED", {}, raising=False)      # hostd restarted
    refused = client.get("/v1/connect/status", headers=auth())
    assert refused.status_code == 503 and refused.json() == {"detail": "vault-audit-unavailable"}

    monkeypatch.setattr(vault_audit, "audit_path", real)
    before = _lines()
    assert _poll(client) == first, "the refused open was not remembered as an answer"
    assert 0 < _lines() - before <= HELD


def test_polls_arriving_together_at_a_change_open_the_entry_once_between_them(client, monkeypatch):
    """The lock covers the open, not just the lookup. The connector screen, the scheduler and the CLI
    poll on their own clocks, so more than one can arrive in the window between an entry changing and
    the first of them finishing its open; each of them opening it would write a row for the one change."""
    _connect()
    _poll(client)
    _connect(account="someone-else@example.test")           # a reconnect: the sealed entry changed

    real = connectors_mod.read_token

    def slow(slug):
        time.sleep(0.05)          # long enough that every thread is inside `status` before the first finishes
        return real(slug)

    monkeypatch.setattr(connectors_mod, "read_token", slow)
    threads_n = 8
    gate = threading.Barrier(threads_n)
    answers: list[dict] = []
    failures: list[BaseException] = []

    def poll() -> None:
        gate.wait()
        try:
            answers.append(connectors_mod.status("google"))
        except BaseException as exc:      # noqa: BLE001 - reported below, from the main thread
            failures.append(exc)

    before = _lines()
    workers = [threading.Thread(target=poll) for _ in range(threads_n)]
    for worker in workers:
        worker.start()
    for worker in workers:
        worker.join(timeout=30)

    assert not failures, failures
    assert len(answers) == threads_n and all(a["account"] == "someone-else@example.test" for a in answers), (
        "a poll at the change served the answer the entry had before it")
    assert [(r["action"], r["path"], r["outcome"]) for r in _rows_since(before)] == [("get", "google", "ok")], (
        f"{threads_n} polls at one change wrote more than the one row that records it")
