"""The cloud-grant pause is a decided row like any other."""

from __future__ import annotations

import json

import pytest

from tests.doubles import fresh_db
from core.agent.loop import replay as replay_mod
from core.agent.loop import route_gate
from core.security import approvals as approvals_mod
from core.security import approval_queue
from core.security import audit as audit_mod
from core.security import decision_mac
from core.types import Caps, Route, now_ms

KEY = "a-test-approval-key-not-a-real-one"


@pytest.fixture
def conn(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_DB", str(tmp_path / "openassist.db"))
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    c = fresh_db(tmp_path / "openassist.db")
    yield c
    c.close()


def _gate(conn, trace: str) -> int:
    """A run parked on the route-level cloud ask, filed the way the pause files it."""
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, route) "
        "VALUES (?,?,?,?,?,?,?,?)",
        (trace, "a task", "work", "hard", "claude_code", now_ms(), "needs_approval",
         json.dumps(Route(adapter="claude_code", ns="work",
                          caps=Caps(1, 1, 1.0)).to_dict())))
    approval_id = audit_mod.file_cloud_ask(conn, trace_id=trace, ns="work", principal="owner",
                                           digest="work/hard")
    conn.commit()
    return approval_id


def _forge(conn, approval_id: int, decision="approved") -> None:
    conn.execute("UPDATE approvals SET decided_at = ?, decision = ?, decided_by = 'owner' "
                 "WHERE id = ?", (now_ms(), decision, approval_id))
    conn.commit()


def test_a_gate_row_the_agent_wrote_directly_does_not_resume(conn):
    _forge(conn, _gate(conn, "t-forged"))
    plan = replay_mod.plan_resume(conn, "t-forged")
    assert not plan.resumable
    for part in ("no signature this process can verify", "for the cloud grant on record",
                 "decided_mac is absent", "the key is set here",
                 "stop the run and ask again"):
        assert part in plan.reason
    assert "asked for again" not in plan.reason


def test_a_gate_the_console_signed_does_resume(conn):
    approval_id = _gate(conn, "t-real")
    assert approvals_mod.decide(conn, approval_id, "approved", by="token:abc") is True
    plan = replay_mod.plan_resume(conn, "t-real")
    assert plan.kind == "fresh"
    assert plan.reason == "grant approved — execute on the recorded route"


def test_a_gate_decision_cannot_be_promoted_from_denied(conn):
    approval_id = _gate(conn, "t-flip")
    assert approvals_mod.decide(conn, approval_id, "denied", by="token:abc") is True
    conn.execute("UPDATE approvals SET decision = 'approved' WHERE id = ?", (approval_id,))
    conn.commit()
    plan = replay_mod.plan_resume(conn, "t-flip")
    assert not plan.resumable and "does not match this row" in plan.reason


def test_a_gate_tag_cannot_be_lifted_off_another_run(conn):
    real = _gate(conn, "t-source")
    assert approvals_mod.decide(conn, real, "approved", by="token:abc") is True
    stolen = conn.execute("SELECT decided_mac, decided_at FROM approvals WHERE id = ?",
                          (real,)).fetchone()
    target = _gate(conn, "t-target")
    conn.execute("UPDATE approvals SET decided_at = ?, decision = 'approved', decided_mac = ? "
                 "WHERE id = ?", (stolen["decided_at"], stolen["decided_mac"], target))
    conn.commit()
    plan = replay_mod.plan_resume(conn, "t-target")
    assert not plan.resumable and "does not match this row" in plan.reason


def test_answering_here_resumes_only_a_signed_denial(conn):
    signed = _gate(conn, "t-here")
    assert approvals_mod.decide(conn, signed, "denied", by="token:abc") is True
    plan = replay_mod.plan_resume(conn, "t-here", sending_refused=True)
    assert plan.kind == "fresh"
    assert plan.reason == "sending refused — answering on this machine instead"

    refused = replay_mod.plan_resume(conn, "t-here")
    assert not refused.resumable and "was denied" in refused.reason

    _forge(conn, _gate(conn, "t-here-forged"), "denied")
    forged = replay_mod.plan_resume(conn, "t-here-forged", sending_refused=True)
    assert not forged.resumable and "no signature" in forged.reason


def test_a_gate_the_clock_closed_does_not_resume_with_or_without_the_key(
        conn, monkeypatch):
    approval_id = _gate(conn, "t-expired")
    monkeypatch.setattr(approval_queue, "close_paused_run", lambda *a, **k: None)
    closed = approval_queue.expire_stale(conn, now=now_ms() + 10 * 24 * 3600 * 1000)
    assert closed == [approval_id]
    assert conn.execute("SELECT decision FROM approvals WHERE id = ?",
                        (approval_id,)).fetchone()[0] == "expired"

    keyed = replay_mod.plan_resume(conn, "t-expired")
    assert not keyed.resumable and "no signature" in keyed.reason

    monkeypatch.delenv(decision_mac.KEY_ENV)
    keyless = replay_mod.plan_resume(conn, "t-expired")
    assert not keyless.resumable
    assert "was not approved" in keyless.reason and "expired" not in keyless.reason

    # Control: a keyless approved row passes through, as the agent's advisory check means.
    other = _gate(conn, "t-keyless-ok")
    _forge(conn, other)
    assert replay_mod.plan_resume(conn, "t-keyless-ok").kind == "fresh"


def _row(decision, *, decided=True, signed=False, approval_id=7):
    row = {"id": approval_id, "trace_id": "t", "span_id": "route:cloud-ask", "tool": "cloud", "rule": "cloud-ask-needs-grant",
           "ns": "work", "decision": decision, "decided_at": 5 if decided else None,
           "decided_mac": None, "scope": None, "route_sha256": "ab" * 32}
    if signed:
        row["decided_mac"] = decision_mac.tag(
            approval_id=approval_id, trace_id="t", span_id="route:cloud-ask", tool="cloud",
            decision=decision, decided_at=5, content_sha256=row["route_sha256"])
    return row


def test_a_signed_gate_whose_rule_is_not_a_cloud_question_does_not_resume(conn):
    """The tag covers the row's id, run, span, tool and word, not its rule, and the agent can write the column."""
    approval_id = _gate(conn, "t-rule")
    assert approvals_mod.decide(conn, approval_id, "approved", by="token:abc") is True
    for rule in ("MODE:ask", "PLUGIN:install", "private-data", "", None):
        conn.execute("UPDATE approvals SET rule = ? WHERE id = ?", (rule, approval_id))
        conn.commit()
        plan = replay_mod.plan_resume(conn, "t-rule")
        assert not plan.resumable and "not a question about the cloud" in plan.reason
        assert not rule or rule not in plan.reason, "the stored rule is not echoed"


def test_both_questions_the_gate_asks_resume_on_a_tap(conn):
    for n, rule in enumerate(("cloud-ask-needs-grant", audit_mod.SENSITIVE_ASK_RULE)):
        trace = f"t-both-{n}"
        conn.execute(
            "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, route) VALUES (?,?,?,?,?,?,?,?)",
            (trace, "a task", "work", "hard", "claude_code", now_ms(), "needs_approval",
             json.dumps(Route(adapter="claude_code", ns="work", caps=Caps(1, 1, 1.0)).to_dict())))
        approval_id = audit_mod.file_cloud_ask(conn, trace_id=trace, ns="work", principal="owner", digest="work/hard", rule=rule)
        conn.commit()
        assert approvals_mod.decide(conn, approval_id, "approved", by="token:abc") is True
        assert replay_mod.plan_resume(conn, trace).kind == "fresh"


def test_the_gate_rules_are_the_two_questions_that_are_filed_at_the_gate():
    assert route_gate.GATE_RULES == frozenset({"cloud-ask-needs-grant", audit_mod.SENSITIVE_ASK_RULE})


def test_the_refusal_runs_decided_then_signed_then_the_rule_then_the_word(monkeypatch):
    monkeypatch.setenv("OPENASSIST_IN_CONTAINER", "1")
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    assert "nobody has decided" in route_gate.refusal(
        _row(None, decided=False), sending_refused=False)
    assert "no signature" in route_gate.refusal(_row("expired"), sending_refused=False)
    assert "was not approved" in route_gate.refusal(
        _row("expired", signed=True), sending_refused=False)
    assert route_gate.refusal(_row("approved", signed=True), sending_refused=False) is None
    other = {**_row("approved", signed=True), "rule": "MODE:ask"}
    assert "not a question about the cloud" in route_gate.refusal(other, sending_refused=False)
    assert "no signature" in route_gate.refusal({**_row("approved"), "rule": "MODE:ask"}, sending_refused=False), "the signature is read first"


def test_why_unverified_changes_one_word_and_the_clause(monkeypatch):
    monkeypatch.setenv(decision_mac.KEY_ENV, KEY)
    row = {"id": 3, "decided_mac": "x"}
    a = route_gate.why_unverified(row, "call", "REMEDY")
    b = route_gate.why_unverified(row, "cloud grant", "OTHER")
    assert a.replace("call", "cloud grant", 1).replace("REMEDY", "OTHER") == b
    assert a.endswith("Measured: decided_mac does not match this row; the key is set here.")
