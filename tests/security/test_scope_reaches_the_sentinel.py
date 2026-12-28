"""A tap's scope reaches the guard exactly as it was signed."""

from __future__ import annotations

import json
import types

import pytest

from core.security.approvals import PRIVATE_DATA_RULE, decide             # first: `approvals` is every caller's import home (a cycle otherwise)
from core.agent.render import approval_fields
from core.agent.resume import ResumeMixin
from core.security import decision_mac, previews
from core.types import now_ms
from core.util import fingerprint
from tests.doubles import fresh_db

KEY = "a-test-approval-key-not-a-real-one"
TOOL, NS, CWD = "web_search", "work", "/data/scratch/run-1"
TRACE, SPAN = "t-private", "toolu_private"
ARGS = {"query": "Thaddeus Bluefinch accountant"}


@pytest.fixture()
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    c = fresh_db(tmp_path / "t.db")
    yield c
    c.close()


def _held(conn, rule: str) -> int:
    sha = fingerprint.input_sha256(TOOL, ARGS, NS, CWD)
    conn.execute("INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status) VALUES (?,?,?,?,?,?,?)",
                 (TRACE, "find my accountant", NS, "hard", "ollama", now_ms(), "needs_approval"))
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, input_sha256, cwd) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (TRACE, SPAN, NS, TOOL, rule, "x", now_ms(), "web_search: Thaddeus Bluefinch accountant", sha, CWD))
    conn.commit()
    action = "web_search: Thaddeus Bluefinch accountant"
    held = previews.held_dir()
    held.mkdir(parents=True, exist_ok=True)
    (held / f"{SPAN}.json").write_text(json.dumps({
        "span_id": SPAN, "trace_id": TRACE, "ns": NS, "tool": TOOL, "ts_ms": now_ms(), "action": action, "input_sha256": sha, "cwd": CWD, "input": ARGS,
        "preview_mac": decision_mac.preview_tag(trace_id=TRACE, span_id=SPAN, tool=TOOL, action=action, content_sha256=sha)}), encoding="utf-8")
    previews.fold_held_call(conn, SPAN, TRACE, ARGS)
    return int(cur.lastrowid)


def _tag_the_guard_computes(fields: dict) -> str | None:
    """`decisionTagMatches`: the tag over what the call PRESENTS (id, tool, stamp, fingerprint, scope), with the call's own trace and span."""
    return decision_mac.tag(approval_id=fields["approval_id"], trace_id=TRACE, span_id=SPAN, tool=fields["approved_tool"], decision="approved",
                            decided_at=fields["approval_decided_at"], content_sha256=fields["approved_sha256"], scope=fields.get("approval_scope"))


@pytest.mark.parametrize("rule,scope", [(PRIVATE_DATA_RULE, "mark"), ("irreversible-needs-approval", "run"),
                                        (PRIVATE_DATA_RULE, "once"), ("irreversible-needs-approval", None)])
def test_the_scope_the_door_signed_is_the_scope_the_agent_presents(conn, rule, scope):
    card = _held(conn, rule)
    assert decide(conn, card, "approved", by="owner", scope=scope)
    approval = ResumeMixin._approval_for(types.SimpleNamespace(conn=conn), TRACE, SPAN, TOOL)
    assert approval is not None
    fields = approval_fields(approval)
    assert fields.get("approval_scope") == (scope if scope in ("run", "mark") else None), "the scope that widens travels; once travels as nothing"
    assert _tag_the_guard_computes(fields) == fields["approval_mac"], "the guard recomputes the tag from what is presented: it must be the one the door wrote"
