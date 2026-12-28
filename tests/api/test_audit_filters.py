"""`GET /audit`'s tool/ns/rule/decision chips."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from core.api import create_app
from core.api.v1.ledger import _NO_SEARCH, _audit_lines, _search_summary
from tests.doubles import fresh_db


@pytest.fixture()
def db(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_API_TOKEN", "audit-filter-test-token")
    path = tmp_path / "openassist.db"
    conn = fresh_db(path)
    conn.close()
    return path


@pytest.fixture()
def client(db):
    return TestClient(create_app(db))


@pytest.fixture()
def auth():
    return {"Authorization": "Bearer audit-filter-test-token"}


def _write(directory, name, records):
    path = directory / name
    path.write_text("".join(json.dumps(r) + "\n" for r in records), encoding="utf-8")
    return path


@pytest.fixture()
def mixed(tmp_path):
    """One file, six lines, spanning two tools, two namespaces, two rules, three decisions."""
    _write(tmp_path, "gateway-20260820.jsonl", [
        {"trace_id": "t1", "tool": "Bash", "ns": "work", "rule": "shell.any", "decision": "allow"},
        {"trace_id": "t2", "tool": "Bash", "ns": "work", "rule": "shell.any", "decision": "deny"},
        {"trace_id": "t3", "tool": "Bash", "ns": "personal", "rule": "shell.any", "decision": "allow"},
        {"trace_id": "t4", "tool": "Write", "ns": "work", "rule": "file.write", "decision": "need_approval"},
        {"trace_id": "t5", "tool": "Write", "ns": "personal", "rule": "file.write", "decision": "deny"},
        {"trace_id": "t6", "tool": "Read", "ns": "work", "rule": "file.read", "decision": "allow"},
    ])
    return tmp_path


def test_tool_filters_the_population_before_the_count(mixed):
    got = _audit_lines(mixed, 100, tool="Bash")
    assert got["total"] == 3, "3 Bash lines exist; the filter must narrow the count, not just the draw"
    assert {r["trace_id"] for r in got["lines"]} == {"t1", "t2", "t3"}


def test_ns_filters_the_population_before_the_count(mixed):
    got = _audit_lines(mixed, 100, ns="personal")
    assert got["total"] == 2
    assert {r["trace_id"] for r in got["lines"]} == {"t3", "t5"}


def test_rule_filters_the_population_before_the_count(mixed):
    got = _audit_lines(mixed, 100, rule="file.write")
    assert got["total"] == 2
    assert {r["trace_id"] for r in got["lines"]} == {"t4", "t5"}


def test_decision_filters_the_population_before_the_count(mixed):
    got = _audit_lines(mixed, 100, decision="deny")
    assert got["total"] == 2, '2 denials exist on disk'
    assert {r["trace_id"] for r in got["lines"]} == {"t2", "t5"}


def test_a_narrow_window_still_reports_a_true_zero(mixed):
    """A filter that matches nothing is a true population of zero."""
    got = _audit_lines(mixed, 100, tool="Bash", decision="need_approval")
    assert got["total"] == 0
    assert got["lines"] == []


def test_params_compose_with_each_other(mixed):
    """tool + decision together narrow further than either alone — the population is the intersection."""
    got = _audit_lines(mixed, 100, tool="Bash", decision="allow")
    assert got["total"] == 2
    assert {r["trace_id"] for r in got["lines"]} == {"t1", "t3"}

    got_all_four = _audit_lines(
        mixed, 100, tool="Bash", ns="work", rule="shell.any", decision="allow")
    assert got_all_four["total"] == 1
    assert got_all_four["lines"][0]["trace_id"] == "t1"


def test_a_chip_composes_with_the_existing_day_and_trace_id_params(mixed):
    """tool/ns/rule/decision are new; day and trace_id already existed."""
    got = _audit_lines(mixed, 100, day="2026-08-20", tool="Write")
    assert got["total"] == 2
    assert {r["trace_id"] for r in got["lines"]} == {"t4", "t5"}

    got_none = _audit_lines(mixed, 100, day="2026-08-19", tool="Write")
    assert got_none["total"] == 0, "a day that does not match must not be ignored"

    got_trace = _audit_lines(mixed, 100, trace_id="t2", decision="deny")
    assert got_trace["total"] == 1
    assert got_trace["lines"][0]["trace_id"] == "t2"

    got_trace_mismatch = _audit_lines(mixed, 100, trace_id="t2", decision="allow")
    assert got_trace_mismatch["total"] == 0, "t2 is a deny; asking for allow must find nothing"


def test_the_endpoint_wires_all_four_params_through(mixed, client, auth, monkeypatch):
    """The tests above pin `_audit_lines` directly."""
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(mixed))

    resp = client.get("/api/v1/audit", params={"tool": "Bash", "decision": "deny"}, headers=auth)
    assert resp.status_code == 200
    body = resp.json()
    assert body["total"] == 1, body
    assert body["lines"][0]["trace_id"] == "t2"


def test_the_counts_ride_the_walk_that_is_already_happening(mixed):
    """`counts` is a tally over the SAME loop, not a second read of the same fourteen files."""
    whole = _audit_lines(mixed, 100)
    assert whole["counts"] == {"allow": 3, "deny": 2, "need_approval": 1, "hosts": 0,
                               "search": _search_summary(_NO_SEARCH)}
    assert sum(whole["counts"][k] for k in ("allow", "deny", "need_approval")) == whole["total"]

    narrowed = _audit_lines(mixed, 100, tool="Bash")
    assert narrowed["counts"]["allow"] == 2 and narrowed["counts"]["deny"] == 1


def test_a_line_that_knows_where_the_call_was_going_is_counted_apart(tmp_path):
    """The honest number this page owes its reader."""
    _write(tmp_path, "gateway-20260821.jsonl", [
        {"tool": "Bash", "decision": "allow"},
        {"tool": "WebFetch", "decision": "allow", "host": "api.osv.dev"},
        {"tool": "WebFetch", "decision": "deny", "host": ""},
    ])
    got = _audit_lines(tmp_path, 100)
    assert got["total"] == 3 and got["counts"]["hosts"] == 1


def test_a_row_whose_rule_has_a_sentence_carries_it_and_one_whose_rule_has_none_carries_no_key(tmp_path):
    """The owner reads Activity's decision row, not the gateway's rule id."""
    _write(tmp_path, "gateway-20260822.jsonl", [
        {"tool": "Bash", "ns": "work", "rule": "shell-network-has-a-tool", "decision": "deny"},
        {"tool": "Bash", "ns": "work", "rule": "allowed", "decision": "allow"},
    ])
    got = _audit_lines(tmp_path, 100)
    deny_row = next(r for r in got["lines"] if r["decision"] == "deny")
    allow_row = next(r for r in got["lines"] if r["decision"] == "allow")
    assert deny_row["plain"] and "web_fetch" in deny_row["plain"]
    assert allow_row["plain"] == "Nothing blocked this."
    _write(tmp_path, "gateway-20260823.jsonl", [{"tool": "mcp__mail__send", "rule": "plugin-ask", "decision": "need_approval"}])
    assert "plain" not in next(r for r in _audit_lines(tmp_path, 100, day="2026-08-23")["lines"])


def test_an_owner_approved_row_speaks_its_rule_in_words(tmp_path):
    """The Log tells an owner why a call went ahead, not only why one was refused."""
    _write(tmp_path, "gateway-20260824.jsonl", [
        {"tool": "mcp__mail__send_message", "ns": "work", "rule": "approved-by-owner", "decision": "allow"}])
    row = _audit_lines(tmp_path, 100, day="2026-08-24")["lines"][0]
    assert row["plain"] == "You already approved this exact action."


def test_no_audit_directory_still_answers_with_a_zeroed_tally(client):
    """Zero is a claim; a missing key is an admission that nobody looked."""
    body = client.get("/api/v1/audit").json()
    assert body["counts"] == {"allow": 0, "deny": 0, "need_approval": 0, "hosts": 0,
                              "search": _search_summary(_NO_SEARCH)}
    assert body["total"] == 0


@pytest.fixture()
def searches(tmp_path):
    """One `broker-searched` row per outcome, a `dispatch_failed` row under a DIFFERENT rule."""
    _write(tmp_path, "gateway-20260925.jsonl", [
        {"tool": "web_search", "rule": "broker-searched", "decision": "executed",
         "outcome": "ok", "results": 8},
        {"tool": "web_search", "rule": "broker-searched", "decision": "executed",
         "outcome": "anomaly", "results": 0},
        {"tool": "web_search", "rule": "broker-searched", "decision": "executed",
         "outcome": "empty", "results": 0},
        {"tool": "web_search", "rule": "broker-searched", "decision": "executed",
         "outcome": "refused", "results": 0},
        {"tool": "web_search", "rule": "broker-dispatch-failed", "decision": "not_run"},
        {"tool": "web_search", "rule": "broker-searched", "decision": "executed"},
        {"tool": "web_fetch", "rule": "broker-fetched", "decision": "executed"},
    ])
    return tmp_path


def test_counts_search_tallies_one_of_each_outcome_and_computes_the_rate(searches):
    """The hand-written day file above: four classified `broker-searched` rows (ok, anomaly, empty, refused)."""
    got = _audit_lines(searches, 100)["counts"]["search"]
    assert got == {"ok": 1, "anomaly": 1, "empty": 1, "refused": 1, "dispatch_failed": 1,
                   "unknown": 1, "total": 5, "rate": 0.4}


def test_counts_search_narrows_with_the_tool_and_rule_chips_like_every_other_count(searches):
    """`counts.search` is a tally over the rows the QUERY returned, same as `counts` itself."""
    got = _audit_lines(searches, 100, tool="web_search")["counts"]["search"]
    assert got["total"] == 5
    narrowed_away = _audit_lines(searches, 100, tool="web_fetch")["counts"]["search"]
    assert narrowed_away == _search_summary(_NO_SEARCH)


def test_counts_search_rate_is_zero_not_null_when_nothing_is_counted(mixed):
    """No `web_search` row at all in `mixed` — `rate` is `0.0`, never `None`."""
    got = _audit_lines(mixed, 100)["counts"]["search"]
    assert got["total"] == 0
    assert got["rate"] == 0.0


def test_an_owners_allow_on_a_parked_card_is_not_a_refusal(tmp_path):
    """The sentinel closes a parked call's file when the owner decides it, Allow as much as Deny."""
    _write(tmp_path, "gateway-20260820.jsonl", [
        {"trace_id": "t1", "tool": "mcp__files__write_file", "ns": "work", "rule": "irreversible-needs-approval", "decision": "deny"},
        {"trace_id": "t1", "tool": "mcp__files__write_file", "ns": "work", "rule": "park-closed", "decision": "deny"},
        {"trace_id": "t2", "tool": "mcp__files__write_file", "ns": "work", "rule": "park-closed", "decision": "deny"},
    ])
    refused = _audit_lines(tmp_path, 100, decision="deny")
    assert [r["rule"] for r in refused["lines"]] == ["irreversible-needs-approval"] and refused["total"] == 1
    assert refused["counts"]["deny"] == 1 and refused["counts"].get("closed", 0) == 0
    everything = _audit_lines(tmp_path, 100)
    assert everything["total"] == 3 and everything["counts"]["closed"] == 2 and everything["counts"]["deny"] == 1
    named = _audit_lines(tmp_path, 100, rule="park-closed", decision="deny")
    assert named["total"] == 2, "asked for by name, the record still answers"
