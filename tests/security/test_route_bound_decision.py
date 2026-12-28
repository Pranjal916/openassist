"""A cloud-grant tap is signed over the route the run recorded, so rewriting the route after the tap
cannot redirect the resume.
"""

from __future__ import annotations

import json

import pytest

from core.agent.loop import replay as replay_mod
from core.security import approvals as approvals_mod
from core.security import audit as audit_mod
from core.security import decision_mac
from core.security import route_binding
from core.types import Caps, Route, now_ms
from tests.doubles import fresh_db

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


def _route(**over) -> dict:
    base = dict(adapter="claude_code", ns="work", caps=Caps(1, 1, 1.0),
                model="opus", local_only=False)
    base.update(over)
    return Route(**base).to_dict()


def _gate(conn, trace: str, *, route: dict | None = None, ns="work", tier="hard") -> int:
    """A run parked on the route-level cloud ask, with the route it recorded before pausing."""
    route = route or _route()
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, model, route, started_ts, status) "
        "VALUES (?,?,?,?,?,?,?,?,?)",
        (trace, "a task", ns, tier, route["adapter"], route["model"], json.dumps(route),
         now_ms(), "needs_approval"))
    approval_id = audit_mod.file_cloud_ask(conn, trace_id=trace, ns=ns, principal="owner",
                                           digest="work/hard")
    conn.commit()
    return approval_id


def _approved(conn, trace: str, **kw) -> int:
    approval_id = _gate(conn, trace, **kw)
    assert approvals_mod.decide(conn, approval_id, "approved", by="owner") is True
    return approval_id


def _set(conn, sql: str, *args) -> None:
    conn.execute(sql, args)
    conn.commit()


def _gate_row(conn, trace: str) -> dict:
    rows = [r for r in decision_mac.decided_rows(conn, trace)
            if r["span_id"] == audit_mod.ROUTE_GATE_SPAN]
    assert len(rows) == 1
    return rows[0]


def _refused(conn, trace: str):
    plan = replay_mod.plan_resume(conn, trace)
    assert plan.kind == "none" and not plan.resumable
    return plan.reason


def test_an_untouched_approved_gate_resumes_and_verifies(conn):
    """The control every wall below leans on: a refusal of everything would pass them all."""
    _approved(conn, "t-ok")
    plan = replay_mod.plan_resume(conn, "t-ok")
    assert plan.kind == "fresh" and plan.resumable, plan.reason
    assert _gate_row(conn, "t-ok")["verified"] is True


@pytest.mark.parametrize("mac", [None, "forged"])
def test_a_gate_with_no_valid_tag_does_not_resume(conn, mac):
    approval_id = _gate(conn, "t-unsigned")
    _set(conn, "UPDATE approvals SET decided_at = ?, decision = 'approved', decided_mac = ? "
               "WHERE id = ?", now_ms(), mac, approval_id)
    _refused(conn, "t-unsigned")


@pytest.mark.parametrize("name,sql,args", [
    ("model changed in the route",
     "UPDATE runs SET route = ? WHERE trace_id = ?", (json.dumps(_route(model="gpt")),)),
    ("local_only flipped in the route",
     "UPDATE runs SET route = ? WHERE trace_id = ?", (json.dumps(_route(local_only=True)),)),
    ("tier rewritten", "UPDATE runs SET tier = ? WHERE trace_id = ?", ("cheap",)),
    ("ns rewritten", "UPDATE runs SET ns = ? WHERE trace_id = ?", ("personal",)),
])
def test_a_route_edited_after_the_tap_is_refused_and_not_vouched(conn, name, sql, args):
    _approved(conn, "t-edit")
    _set(conn, sql, *args, "t-edit")
    reason = _refused(conn, "t-edit")
    assert "decided_mac does not match this row" in reason, name
    assert "The tag also covers the run's ns, tier and route." in reason, name
    assert "predates" not in reason, name
    assert _gate_row(conn, "t-edit")["verified"] is False, name


@pytest.mark.parametrize("column,value", [("adapter", "ollama"), ("model", "haiku")])
def test_columns_that_drifted_from_the_signed_route_are_refused(conn, column, value):
    """Neither column is in the digest, so the tag still verifies: the tap was genuine and the row was tampered with."""
    _approved(conn, "t-drift")
    _set(conn, f"UPDATE runs SET {column} = ? WHERE trace_id = ?", value, "t-drift")
    reason = _refused(conn, "t-drift")
    assert "adapter and model columns" in reason and "route it recorded names" in reason
    assert repr(value) in reason
    assert _gate_row(conn, "t-drift")["verified"] is True


def test_a_tag_signed_before_route_binding_is_refused(conn):
    approval_id = _approved(conn, "t-legacy")
    row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    old = decision_mac.tag(approval_id=approval_id, trace_id="t-legacy", span_id=row["span_id"],
                           tool=row["tool"], decision="approved", decided_at=row["decided_at"],
                           content_sha256="")
    _set(conn, "UPDATE approvals SET decided_mac = ? WHERE id = ?", old, approval_id)
    assert "predates route binding" in _refused(conn, "t-legacy")
    assert _gate_row(conn, "t-legacy")["verified"] is False


def test_a_flipped_decision_on_an_untouched_route_is_not_blamed_on_the_route(conn):
    """The word was changed, not the route, so the sentence must not name a route change."""
    approval_id = _gate(conn, "t-flip")
    assert approvals_mod.decide(conn, approval_id, "denied", by="owner") is True
    _set(conn, "UPDATE approvals SET decision = 'approved' WHERE id = ?", approval_id)
    said = _refused(conn, "t-flip")
    assert "decided_mac does not match this row" in said
    assert "differ now" not in said and "predates" not in said
    assert "also covers the run's ns, tier and route" in said


def test_a_tag_lifted_onto_another_run_with_the_same_route_is_refused(conn):
    """The routes are identical, so only the trace and id in the tag can refuse this."""
    real = _approved(conn, "t-source")
    stolen = conn.execute("SELECT decided_at, decision, decided_mac FROM approvals WHERE id = ?",
                          (real,)).fetchone()
    target = _gate(conn, "t-target")
    assert route_binding.route_sha256(conn, "t-source") == route_binding.route_sha256(
        conn, "t-target")
    _set(conn, "UPDATE approvals SET decided_at = ?, decision = ?, decided_mac = ? WHERE id = ?",
         stolen["decided_at"], stolen["decision"], stolen["decided_mac"], target)
    assert "decided_mac does not match this row" in _refused(conn, "t-target")


def test_what_a_leg_stamps_after_answering_keeps_the_tap_verified(conn):
    """Control: `chain.stamp_answering` rewrites adapter and model, which are not in the digest."""
    _approved(conn, "t-stamped")
    _set(conn, "UPDATE runs SET status = 'ok', adapter = 'ollama', model = 'qwen' "
               "WHERE trace_id = ?", "t-stamped")
    assert _gate_row(conn, "t-stamped")["verified"] is True


def test_a_keyed_tool_call_approval_does_not_depend_on_the_route(conn):
    """Control (scope): the route binds gates only; a call's tag is over its own content."""
    conn.execute(
        "INSERT INTO runs (trace_id, task, ns, tier, adapter, route, started_ts, status) "
        "VALUES ('t-call','a task','work','cheap','ollama','{}',?, 'running')", (now_ms(),))
    cur = conn.execute(
        "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, "
        "input_digest) VALUES ('t-call','toolu_01','work','Bash','irreversible-needs-approval',"
        "'because',?, 'git push')", (now_ms(),))
    conn.commit()
    assert approvals_mod.decide(conn, int(cur.lastrowid), "approved", by="owner") is True
    _set(conn, "UPDATE runs SET route = ?, tier = 'hard' WHERE trace_id = 't-call'",
         json.dumps(_route()))
    row = conn.execute("SELECT * FROM approvals WHERE id = ?", (cur.lastrowid,)).fetchone()
    assert decision_mac.matches(row)
    (only,) = decision_mac.decided_rows(conn, "t-call")
    assert "route_sha256" not in only and only["verified"] is True


def test_a_sentinel_trace_gate_signs_and_verifies_as_before(conn):
    """Control: an offer has no run row, so its digest is '' and its tag is the old tag."""
    approval_id = audit_mod.file_cloud_offer(conn, ns="work", principal="job:nightly",
                                             job="nightly")
    # A denial: an offer's approval is executed, and its executor inputs need a job on record.
    assert approvals_mod.decide(conn, approval_id, "denied", by="owner") is True
    row = conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone()
    assert route_binding.route_sha256(conn, row["trace_id"]) == ""
    assert row["decided_mac"] == decision_mac.tag(
        approval_id=approval_id, trace_id=row["trace_id"], span_id=row["span_id"],
        tool=row["tool"], decision="denied", decided_at=row["decided_at"], content_sha256="")
    assert _gate_row(conn, row["trace_id"])["verified"] is True
    # A caller that attaches no digest is refused even where '' is the right answer.
    assert decision_mac.matches({**dict(row), "route_sha256": ""})
    assert not decision_mac.matches(dict(row))


def test_a_standing_offer_names_where_the_notes_would_go_and_no_removed_seat(conn):
    """The card's sentence names the off-machine provider lane, not the `claude` CLI seat phase 1 removed (claude.md invariant 8)."""
    approval_id = audit_mod.file_cloud_offer(conn, ns="work", principal="job:nightly",
                                             job="nightly")
    digest = conn.execute("SELECT input_digest FROM approvals WHERE id = ?",
                          (approval_id,)).fetchone()["input_digest"]
    assert "claude" not in digest.lower()
    assert "a model provider off this machine" in digest


def test_a_gate_row_naming_no_route_is_refused_where_a_key_is_held(conn):
    approval_id = _approved(conn, "t-bare")
    row = dict(conn.execute("SELECT * FROM approvals WHERE id = ?", (approval_id,)).fetchone())
    assert decision_mac.matches({**row, "route_sha256": route_binding.route_sha256(conn, "t-bare")})
    assert not decision_mac.matches(row)
    assert not decision_mac.matches({**row, "route_sha256": None})


def test_without_a_key_a_forged_route_still_plans_fresh(conn, monkeypatch):
    """Control: with no key held the check is advisory, exactly as before."""
    _approved(conn, "t-keyless")
    monkeypatch.delenv(decision_mac.KEY_ENV)
    monkeypatch.delenv("OPENASSIST_IN_CONTAINER")
    _set(conn, "UPDATE runs SET route = ?, tier = 'cheap', adapter = 'ollama' "
               "WHERE trace_id = ?", json.dumps(_route(model="gpt")), "t-keyless")
    assert replay_mod.plan_resume(conn, "t-keyless").kind == "fresh"


def test_the_digest_ignores_adapter_and_model_columns_and_reads_the_rest(conn):
    _gate(conn, "t-digest")
    first = route_binding.route_sha256(conn, "t-digest")
    _set(conn, "UPDATE runs SET adapter = 'x', model = 'y' WHERE trace_id = 't-digest'")
    assert route_binding.route_sha256(conn, "t-digest") == first
    _set(conn, "UPDATE runs SET tier = 'cheap' WHERE trace_id = 't-digest'")
    assert route_binding.route_sha256(conn, "t-digest") != first
    assert route_binding.route_sha256(conn, "no-such-trace") == ""
    assert route_binding.route_drift(conn, "no-such-trace") is None


def test_a_route_that_does_not_parse_or_names_no_adapter_is_drift(conn):
    _gate(conn, "t-legacy-route")
    for text in ("not json", "", None):
        _set(conn, "UPDATE runs SET route = ? WHERE trace_id = 't-legacy-route'", text)
        assert "route it recorded names None" in route_binding.route_drift(
            conn, "t-legacy-route")


def test_a_row_whose_rule_was_rewritten_to_another_card_is_not_signed_over_the_cloud_route(conn):
    """The card is chosen by the row's rule and the route by its span, and the room can write both columns."""
    from core.util import fingerprint

    approval_id = _gate(conn, "t-forged")
    ls = {"command": "ls"}
    conn.execute("UPDATE approvals SET rule = 'irreversible-needs-approval', tool = 'Bash', input_digest = 'ls', input_sha256 = ? WHERE id = ?",
                 (fingerprint.input_sha256("Bash", ls, "work", ""), approval_id))
    conn.commit()
    replay_mod.checkpoint(conn, "t-forged", "pending_approval", {"span_id": None, "tool": "Bash", "arguments": ls})
    view = approvals_mod.card_view(conn, approval_id)
    assert view["verified"] and view["preview"]["action"] == "ls", "the harmless card the owner would read"
    assert approvals_mod.decide(conn, approval_id, "approved", by="owner", shown=view["echo"])
    assert _gate_row(conn, "t-forged")["verified"] is False, "the tap on a read card signed the run's cloud route"
    assert not replay_mod.plan_resume(conn, "t-forged").resumable


def test_the_cloud_ask_card_is_still_signed_over_its_route(conn):
    """The control: a gate whose card IS the cloud ask keeps its route-bound tag."""
    approval_id = _gate(conn, "t-honest")
    view = approvals_mod.card_view(conn, approval_id)
    assert view["inputs"]["kind"] == "cloud-ask"
    assert approvals_mod.decide(conn, approval_id, "approved", by="owner", shown=view["echo"])
    assert _gate_row(conn, "t-honest")["verified"] is True
