"""The Approvals page's Standing grants, relayed from the gateway that holds them."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from tests.doubles import fresh_db
from core.security import decision_mac

TOKEN = "grants-test-token"
GATEWAY_TOKEN = "the-standing-gateway-token"


class FakeGateway:
    """The two gateway routes over a dict of live grants, and every request it was sent."""

    def __init__(self):
        self.grants = {"a1b2c3d4e5f60718": {
            "id": "a1b2c3d4e5f60718", "what": "web_fetch · example.com", "tool": "web_fetch",
            "target": "example.com", "scope": "run", "granted_at": 1_790_000_000_000,
            "until": 1_790_001_200_000}}
        self.seen: list[tuple[str, str, str | None]] = []
        gateway = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def _answer(self, status, body):
                raw = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                gateway.seen.append(("GET", self.path, self.headers.get("Authorization")))
                if self.path != "/grants":
                    return self._answer(404, {"error": "no route"})
                self._answer(200, {"version": 7, "grants": list(gateway.grants.values())})

            def do_POST(self):
                gateway.seen.append(("POST", self.path, self.headers.get("Authorization")))
                asked = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
                if gateway.grants.pop(asked.get("id"), None) is None:
                    return self._answer(404, {"version": 7, "revoked": False,
                                              "error": "no live grant has that id"})
                self._answer(200, {"version": 7, "revoked": True})

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server.server_port}"


@pytest.fixture
def wired(tmp_path, monkeypatch):
    gateway = FakeGateway()
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
    monkeypatch.setenv("OPENASSIST_GATEWAY_URL", gateway.url)
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", GATEWAY_TOKEN)
    db_path = tmp_path / "openassist.db"
    conn = fresh_db(db_path)
    client = TestClient(create_app(db_path))
    client.headers.update({"Authorization": f"Bearer {TOKEN}"})
    yield client, conn, gateway
    gateway.server.shutdown()
    conn.close()


def test_the_list_is_the_gateways_own_with_the_standing_bearer(wired):
    client, _, gateway = wired
    answer = client.get("/api/v1/approvals/grants")
    assert answer.status_code == 200, answer.text
    (grant,) = answer.json()["grants"]
    assert (grant["what"], grant["scope"], grant["until"]) == (
        "web_fetch · example.com", "run", 1_790_001_200_000)
    assert gateway.seen == [("GET", "/grants", f"Bearer {GATEWAY_TOKEN}")]


def test_a_private_mark_allowed_in_a_chat_is_listed_with_its_scope_for_the_page_to_say_how_far_it_reaches(wired):
    """The gateway lists a mark given in a chat as scope `chat` (until Start clean, at most seven days)."""
    client, _, gateway = wired
    gateway.grants["c0ffee00c0ffee00"] = {"id": "c0ffee00c0ffee00", "what": "private data · a name from your notes (People › Sam Lee)", "tool": "private data",
                                          "target": "a name from your notes (People › Sam Lee)", "scope": "chat", "granted_at": 1_790_000_000_000,
                                          "until": 1_790_000_000_000 + 7 * 86_400_000}
    scopes = {g["id"]: g["scope"] for g in client.get("/api/v1/approvals/grants").json()["grants"]}
    assert scopes["c0ffee00c0ffee00"] == "chat" and scopes["a1b2c3d4e5f60718"] == "run"


def _tapped(conn, decided_by: str) -> str:
    """An approval the owner decided, as the console records it."""
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "decided_at, decision, decided_by, decided_via) "
        "VALUES ('t-1', 's-1', 'work', 'bash', 'IRREVERSIBLE', 'held', 1, 2, 'approved', ?, 'single')",
        (decided_by,))
    conn.commit()
    return str(cur.lastrowid)


def test_a_grant_lists_who_gave_it_and_when_it_last_covered_a_call(wired):
    client, conn, gateway = wired
    who = "session:ab12cd34@127.0.0.1"
    used_id, idle_id = "a1b2c3d4e5f60718", "0f0f0f0f0f0f0f0f"
    gateway.grants[used_id].update(approval_id=_tapped(conn, who), last_used=1_790_000_600_000)
    gateway.grants[idle_id] = {
        "id": idle_id, "what": "bash · rm -rf /workspace/*", "tool": "bash",
        "target": "rm -rf /workspace/*", "scope": "run", "granted_at": 1_790_000_100_000,
        "until": 1_790_001_300_000, "approval_id": _tapped(conn, "token:99aa99aa@10.0.0.2")}
    by_id = {g["id"]: g for g in client.get("/api/v1/approvals/grants").json()["grants"]}
    assert (by_id[used_id]["given_by"], by_id[used_id]["last_used"]) == (who, 1_790_000_600_000)
    assert by_id[idle_id]["given_by"] == "token:99aa99aa@10.0.0.2"
    assert by_id[idle_id]["last_used"] is None, "a grant nothing has repeated says so with null"
    assert by_id[used_id]["approval_id"] == int(gateway.grants[used_id]["approval_id"]), "a grant names the card whose tap wrote it"


def test_a_page_with_no_grants_asks_the_ledger_nothing(wired):
    from core.security import standing_grants

    client, conn, gateway = wired
    gateway.grants.clear()
    assert client.get("/api/v1/approvals/grants").json() == {"grants": []}

    class NoQueries:
        def execute(self, *args):
            raise AssertionError("an empty page must not query the ledger")

    assert standing_grants.given_and_last_used(NoQueries(), []) == []
    (bare,) = standing_grants.given_and_last_used(NoQueries(), [{"id": "x", "last_used": 5}])
    assert bare == {"id": "x", "given_by": None, "approval_id": None, "last_used": 5}


def test_a_grant_whose_approval_the_ledger_does_not_hold_has_no_giver(wired):
    client, _, gateway = wired
    gateway.grants["a1b2c3d4e5f60718"]["approval_id"] = "99999"
    (grant,) = client.get("/api/v1/approvals/grants").json()["grants"]
    assert grant["given_by"] is None and grant["last_used"] is None and grant["approval_id"] is None


def test_a_revoke_drops_the_grant_and_is_audited_as_a_decision(wired):
    client, conn, gateway = wired
    answer = client.post("/api/v1/approvals/grants/a1b2c3d4e5f60718/revoke")
    assert answer.status_code == 200, answer.text
    assert answer.json()["revoked"] is True
    assert gateway.grants == {}
    assert client.get("/api/v1/approvals/grants").json()["grants"] == []
    row = conn.execute("SELECT * FROM approvals WHERE id = ?",
                       (answer.json()["audit_id"],)).fetchone()
    assert (row["rule"], row["span_id"], row["input_digest"], row["decision"],
            row["decided_via"]) == ("GRANT:revoke", "a1b2c3d4e5f60718",
                                    "web_fetch · example.com", "denied", "revoked")
    assert row["decided_by"] and row["decided_at"], "the row names who revoked it, and when"
    assert decision_mac.vouches(row), "an untapped closure stands by its shape alone"


def test_an_unknown_or_foreign_id_is_a_404_that_audits_nothing(wired):
    client, conn, gateway = wired
    before = conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0]
    answer = client.post("/api/v1/approvals/grants/not-a-grant-here/revoke")
    assert answer.status_code == 404, answer.text
    assert len(gateway.grants) == 1, "a refused revoke took nothing away"
    assert conn.execute("SELECT COUNT(*) FROM approvals").fetchone()[0] == before


def test_an_unreachable_gateway_is_a_503_and_never_an_empty_list(wired, monkeypatch):
    client, _, gateway = wired
    gateway.server.shutdown()
    gateway.server.server_close()
    assert client.get("/api/v1/approvals/grants").status_code == 503
    assert client.post("/api/v1/approvals/grants/a1b2c3d4e5f60718/revoke").status_code == 503
