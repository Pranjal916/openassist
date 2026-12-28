"""The console's side of a parked call (`core/security/parks.py`, the decide route's park branch;
docs/specs/park-resume.md, "One tap, one call").
"""

# ruff: noqa: F401
from __future__ import annotations

import contextlib
import inspect
import json
import sqlite3
import time
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.agent.loop import replay as replay_mod
from core.runs import cancel as cancel_mod
from core.security import approvals as approvals_store
from core.security import audit as audit_mod
from core.security import decision_mac, gateway_client, turn
from core.security import parks as parks_mod
from core.security import supersede as supersede_mod
from core.tools import tapped
from core.types import Caps, now_ms
from core.util import fingerprint as fingerprint_mod
from core.util import parkfiles
from tests.doubles import fresh_db, shown

TOKEN = "park-test-token"
KEY = "an-approval-key-for-this-suite-only"
TRACE, SPAN, NS, CWD = "task-leg:night-1", "toolu_park_1", "work", "/data/scratch/night-1"
TOOL = "mcp__mail__create_draft"
ARGS = {"to": "sam@example.com", "subject": "the week", "body": "see you"}
ACTION = "create_draft: to sam@example.com, subject the week"


class World:
    """The console, its database, the sentinel's park directory, and every call it makes outward, recorded in order."""

    def __init__(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
        monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
        monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
        monkeypatch.setenv("OPENASSIST_API_TOKEN", TOKEN)
        monkeypatch.setenv("OPENASSIST_APPROVAL_KEY", KEY)
        self.db_path = tmp_path / "openassist.db"
        self.dir = tmp_path / "audit" / "parked"
        self.dir.mkdir(parents=True)
        self.conn = fresh_db(self.db_path)
        self.log: list[tuple] = []
        self.minted: list[str] = []
        self.refuse_mint = ""
        #: Whether the sentinel confirms a close; False is a sentinel that is down.
        self.close_lands = True
        self.spent: bool | None = True
        self.agent_says: dict = {"data": {"draft": "d-1"}}
        self.agent_down = False
        self._patch(monkeypatch)
        self.client = TestClient(create_app(self.db_path))
        self.client.headers.update({"Authorization": f"Bearer {TOKEN}"})

    # --- the scripted parties
    def _patch(self, monkeypatch: pytest.MonkeyPatch) -> None:
        def begin_perform(park_id: str, **_kw):
            self.log.append(("mint", park_id))
            if self.refuse_mint:
                raise turn.PerformRefused(self.refuse_mint, status=409)
            self.minted.append(park_id)
            return turn.Capability(f"perform-capability-for-{park_id}")

        def settle_park(park_id: str, approval_id: str, **_kw):
            with contextlib.closing(migrations.connect(self.db_path)) as own:          # the route runs on its own thread
                row = own.execute("SELECT decided_reason FROM approvals WHERE id = ?", (approval_id,)).fetchone()
            self.log.append(("settle", park_id, approval_id, row["decided_reason"] if row else None))
            return gateway_client.Settled(self.spent)

        def close_park(park_id: str, reason: str, **_kw):
            self.log.append(("close", park_id, reason))
            return self.close_lands

        def release_grants(keys, **_kw):
            self.log.append(("release", tuple(keys)))
            return 0, ""

        def post_perform(plugin, tool, args, **kw):
            self.log.append(("push", plugin, tool, args, kw))
            if self.agent_down:
                from core.clients import cell as cell_client
                raise cell_client.CellUnavailable("the agent is down")
            return dict(self.agent_says)

        monkeypatch.setattr(turn, "begin_perform", begin_perform)
        monkeypatch.setattr(gateway_client, "settle_park", settle_park)
        monkeypatch.setattr(gateway_client, "close_park", close_park)
        monkeypatch.setattr(gateway_client, "release_grants", release_grants)
        monkeypatch.setattr("core.clients.cell.post_perform", post_perform)
        monkeypatch.setattr("core.clients.cell.configured", lambda: True)

        def inline(db_path, park, approval_id, tap, capability):
            parks_mod.carry_out(db_path, park, approval_id, tap, capability)

        monkeypatch.setattr(parks_mod, "start", inline)

        def perform_here(*a, **k):
            raise AssertionError("the console ran a call into a room itself")

        monkeypatch.setattr(tapped, "perform_here", perform_here)

    # --- the sentinel's files
    def park(self, *, span: str = SPAN, trace: str = TRACE, args: dict | None = None, tool: str = TOOL, task: str = "nightly",
             sources: tuple[str, ...] = ("web_fetch https://page.example/a",), age_s: int = 3600, ttl_s: int = 71 * 3600,
             **over) -> parkfiles.Park:
        arguments = ARGS if args is None else args
        sha = fingerprint_mod.input_sha256(tool, arguments, NS, CWD)
        action = over.pop("action", ACTION)
        park_id = over.pop("park_id", "park-" + f"{abs(hash((span, trace))):020x}"[-20:])
        record = {"id": park_id, "task": task, "trace_id": trace, "span_id": span, "ns": NS, "tool": tool, "cwd": CWD, "input_sha256": sha,
                  "rule": "irreversible-needs-approval", "reason": "create_draft sends mail, and this machine asks first",
                  "action": action, "preview_mac": decision_mac.preview_tag(trace_id=trace, span_id=span, tool=tool, action=action, content_sha256=sha) or "",
                  "input": arguments, "sources": list(sources), "read_memory": False, "read_internet": bool(sources),
                  "ts_ms": now_ms() - age_s * 1000, "expires_ms": now_ms() + ttl_s * 1000, **over}
        (self.dir / f"{park_id}.json").write_text(json.dumps(record))
        found = parkfiles.read_one(park_id)
        assert found is not None, record
        return found

    def card(self, park: parkfiles.Park) -> int:
        """The pending row the audit ingest would have filed, from the file (`parks.refile` is the same write `sync` makes)."""
        return parks_mod.refile(self.conn, park)

    def run(self, trace: str = TRACE, status: str = "ok") -> None:
        self.conn.execute("INSERT OR REPLACE INTO runs (trace_id, task, ns, tier, adapter, started_ts, ended_ts, status) VALUES (?,?,?,?,?,?,?,?)",
                          (trace, "nightly", NS, "cheap", "test", now_ms() - 7_200_000, now_ms() - 3_600_000, status))
        self.conn.commit()

    def decide(self, approval_id: int, body: dict | None = None, *, echo: bool = True):
        body = {"decision": "approve", **(body or {})}
        if echo and body.get("decision") == "approve" and "content_sha256" not in body:
            body["content_sha256"] = shown(self.client, approval_id)
        return self.client.post(f"/api/v1/approvals/{approval_id}/decide", json=body)

    def row(self, approval_id: int) -> sqlite3.Row:
        return self.conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()

    def pending(self) -> list[sqlite3.Row]:
        return self.conn.execute("SELECT * FROM approvals WHERE decided_at IS NULL ORDER BY id").fetchall()

    def calls(self, kind: str) -> list[tuple]:
        return [c for c in self.log if c[0] == kind]

    def sync(self):
        return parks_mod.sync(self.conn)


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    yield w
    w.conn.close()


def decided_then_the_console_died(world, park):
    card = world.card(park)
    approvals_store.decide(world.conn, card, "approved", by="owner", shown=shown(world.client, card))
    return card
