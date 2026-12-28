"""The console's memory route as a room meets it: the console, one live capability, a scripted sentinel."""

# ruff: noqa: F401
from __future__ import annotations

import contextlib
import json
import sqlite3
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from core import runtime
from core.api import create_app
from core.db import migrate as migrations
from core.jobs import marks as marks_mod
from core.security import decision_mac, gateway_client
from core.security import posture as posture_mod
from core.types import now_ms
from core.util import fingerprint
from tests.doubles import fresh_db, write_note

CELL_TOKEN = "the-shared-cell-bearer-not-a-real-secret"
KEY = "an-approval-key-for-the-courier-walls-only"
TRACE, SPAN = "t-1", "call-1"
CLEAN = {"memory": False, "internet": False}
TAINTED = {"memory": False, "internet": True}


class World:
    """The console over its own database, with the sentinel scripted: `sentinel` is the posture it answers for the capability's trace, `None` when it cannot be reached."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        for key, value in {"OPENASSIST_DATA_DIR": tmp_path, "OPENASSIST_DB": tmp_path / "openassist.db", "OPENASSIST_CELL_TOKEN": CELL_TOKEN,
                           "OPENASSIST_API_TOKEN": "the-owners-bearer-not-a-real-secret", "OPENASSIST_BRAINS_DIR": tmp_path / "brains",
                           "OPENASSIST_BRIDGE_TOKEN_FILE": tmp_path / "bridge_token", "OPENASSIST_AUDIT_DIR": tmp_path / "audit",
                           "OPENASSIST_MEMORY_DIR": tmp_path / "memory", "OPENASSIST_MEMWRITE_DIR": tmp_path / "memwrite",
                           "OPENASSIST_IN_CONTAINER": "1", decision_mac.KEY_ENV: KEY}.items():
            monkeypatch.setenv(key, str(value))
        (tmp_path / "audit").mkdir()
        monkeypatch.setattr(runtime, "_role", None)
        monkeypatch.setattr("core.security.turn.check_turn", lambda token, **_kw: (token == CELL_TOKEN, TRACE if token == CELL_TOKEN else ""))
        self.tmp_path, self.db_path = tmp_path, tmp_path / "openassist.db"
        self.sentinel: posture_mod.Posture | None = posture_mod.Posture(False, False)
        self.asked: list[str] = []
        self.asked_words: list[str] = []             # the words of a write the sentinel was asked about, beside the trace (`""` for a change that has none)
        self.rebuilds = 0
        monkeypatch.setattr(gateway_client, "read_posture", self._read_posture)
        monkeypatch.setattr(marks_mod, "request_rebuild", self._request_rebuild)
        fresh_db(self.db_path).close()
        self.client = TestClient(create_app(self.db_path))

    def _read_posture(self, trace_id: str, **kw) -> posture_mod.Posture | None:
        self.asked.append(trace_id)
        self.asked_words.append(kw.get("text", ""))
        return self.sentinel

    def _request_rebuild(self) -> None:
        self.rebuilds += 1

    def post(self, call: str, arguments: dict | str | None, *, posture: dict | str | None = CLEAN, approval_id: object = None, id: str = SPAN,
             bearer: str = CELL_TOKEN, **extra) -> object:
        body: dict = {"call": call, "arguments": arguments, "id": id, "posture": posture, **extra}
        if approval_id is not None:
            body["approval_id"] = approval_id
        return self.client.post("/api/v1/courier/memory", json=body, headers={"Authorization": f"Bearer {bearer}"})

    def card(self, tool: str, arguments: dict, *, trace: str = TRACE, span: str = SPAN, decision: str | None = "approved", signed: bool = True,
             ns: str = "memory", cwd: str = "", amended: dict | None = None, spent: bool = False) -> int:
        """One approval row for a held call, decided the way `approval_decide.decide` records a tap: `decision` `None` leaves it pending, `signed` False is what one `UPDATE` from the room yields (a decided row
        with no tag); `amended` is the call the owner edited it into. Returns the approval id."""
        sha = fingerprint.input_sha256(tool, arguments, ns, cwd)
        with contextlib.closing(migrations.connect(self.db_path)) as conn:
            cursor = conn.execute(
                "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, input_sha256, cwd) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (trace, span, ns, tool, "irreversible-needs-approval", "it changes a note", now_ms(), f"{tool} …", sha, cwd))
            approval_id = int(cursor.lastrowid)
            conn.execute("INSERT OR REPLACE INTO approval_previews (span_id, trace_id, kind, ns, diff, created_ms, tool, action, arguments) VALUES (?,?,?,?,?,?,?,?,?)",
                         (span, trace, "tool_call", ns, "", now_ms(), tool, f"{tool} …", json.dumps(arguments)))
            if decision is not None:
                at = now_ms()
                amended_json = json.dumps(amended) if amended is not None else None
                amended_sha = fingerprint.input_sha256(tool, amended, ns, cwd) if amended is not None else None
                conn.execute("UPDATE approvals SET decided_at = ?, decision = ?, decided_by = 'owner', decided_via = 'single', amended_json = ?, amended_sha256 = ? WHERE id = ?",
                             (at, decision, amended_json, amended_sha, approval_id))
                if signed:
                    row = dict(conn.execute("SELECT a.*, p.arguments FROM approvals a LEFT JOIN approval_previews p ON p.span_id = a.span_id AND p.trace_id = a.trace_id WHERE a.id = ?",
                                            (approval_id,)).fetchone())
                    mac = decision_mac.tag(approval_id=approval_id, trace_id=trace, span_id=span, tool=tool, decision=decision, decided_at=at,
                                           content_sha256=decision_mac.content_sha256(row))
                    conn.execute("UPDATE approvals SET decided_mac = ? WHERE id = ?", (mac, approval_id))
            if spent:
                conn.execute("UPDATE approvals SET spent_at = ?, spent_by = 'a-test' WHERE id = ?", (now_ms(), approval_id))
            conn.commit()
        return approval_id

    def approval(self, approval_id: int) -> sqlite3.Row:
        with contextlib.closing(migrations.connect(self.db_path)) as conn:
            return conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()

    def access_rows(self, kind: str = "") -> list[sqlite3.Row]:
        with contextlib.closing(migrations.connect(self.db_path)) as conn:
            return conn.execute("SELECT * FROM memory_access WHERE ? = '' OR kind = ? ORDER BY id", (kind, kind)).fetchall()

    def note(self, relative: str) -> Path:
        return self.tmp_path / "memory" / relative

    def day_note(self) -> str:
        found = list((self.tmp_path / "memory" / "memory").glob("2*.md"))
        return found[0].read_text() if found else ""


@pytest.fixture
def world(tmp_path, monkeypatch) -> World:
    return World(tmp_path, monkeypatch)
