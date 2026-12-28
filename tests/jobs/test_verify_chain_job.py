"""The scheduled chain check: what it measured, with a control beside each wall."""

from __future__ import annotations

import contextlib
import io
import json
import types
from pathlib import Path

import pytest

from core.api.v1 import ops as ops_mod
from core.jobs import builtin as builtin_mod
from core.jobs import chain as chain_mod
from core.jobs import ntfy as ntfy_mod
from core.jobs.scheduler.job import InvalidJob, Job
from core.settings import store as settings_mod
from tests.doubles import fresh_db
from tests.security.test_audit_chain import _chained, _rec

POLICY = json.loads((Path(__file__).resolve().parents[2] / "config" / "policy.json").read_text())


class Ntfy:
    """A fake sentinel and a fake ntfy: records every ask and every send."""

    def __init__(self, allow=True, fail=False):
        self.asked, self.sent, self.allow, self.fail = [], [], allow, fail

    def authorize(self, **kw):
        self.asked.append(kw)
        return types.SimpleNamespace(allowed=self.allow, rule="tool-not-granted", reason="no")

    def opener(self, request, timeout):
        if self.fail:
            raise ConnectionRefusedError("down")
        self.sent.append((request.full_url, request.data.decode()))
        return io.BytesIO(b"")


@pytest.fixture
def ntfy(monkeypatch):
    fake = Ntfy()
    monkeypatch.setattr(ntfy_mod.gateway_client, "authorize", fake.authorize)
    monkeypatch.setattr(ntfy_mod, "_NO_PROXY_OPENER", types.SimpleNamespace(
        open=lambda request, timeout: contextlib.closing(fake.opener(request, timeout))))
    return fake


@pytest.fixture
def stores(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_AUDIT_DIR", str(tmp_path / "audit"))
    (tmp_path / "audit").mkdir()
    conn = fresh_db(tmp_path / "t.db")
    yield tmp_path / "audit", conn
    conn.close()


def _write(directory, *, forge: bool) -> None:
    lines = _chained([_rec("s1"), _rec("s2"), _rec("s3")])
    if forge:
        doctored = json.loads(lines[1])
        doctored["decision"] = "deny"
        lines[1] = json.dumps(doctored, separators=(",", ":"))
    (directory / "gateway-20260828.jsonl").write_text("\n".join(lines) + "\n")


def _topic(conn, topic="demo-alerts"):
    settings_mod.set_value(conn, ntfy_mod.TOPIC_KEY, topic)
    conn.commit()


def test_a_clean_chain_records_no_breaks_and_a_fresh_check_time(stores, ntfy):
    """Measured: the field after one run over an intact ledger. Control: the same run over a forged one."""
    directory, conn = stores
    _write(directory, forge=False)
    _topic(conn)
    chain_mod.check(conn, now=1_700_000_000_000)
    assert chain_mod.state(conn) == {"checked_ms": 1_700_000_000_000, "breaks": [], "alert": "unset"}
    assert ntfy.asked == [] and ntfy.sent == [], "an intact chain must not ask or post"


def test_a_forged_row_is_named_and_posted_once_after_one_sentinel_ask(stores, ntfy):
    """Measured: breaks naming the doctored file:line; the sentinel asks and the sends, with URL, tool and body."""
    directory, conn = stores
    _write(directory, forge=True)
    _topic(conn)
    chain_mod.check(conn, trace_id="tr-1")
    found = chain_mod.state(conn)
    assert len(found["breaks"]) == 1 and "gateway-20260828.jsonl:3" in found["breaks"][0]
    assert found["alert"] == "sent"
    assert len(ntfy.asked) == 1 and ntfy.asked[0]["tool"] == "ntfy_post"
    assert ntfy.asked[0]["trace_id"] == "tr-1"
    assert ntfy.asked[0]["tool_input"]["url"] == "https://ntfy.sh/demo-alerts"
    assert ntfy.asked[0]["tool_input"]["method"] == "POST"
    assert len(ntfy.sent) == 1 and ntfy.sent[0][0] == "https://ntfy.sh/demo-alerts"
    assert "gateway-20260828.jsonl:3" in ntfy.sent[0][1]


def test_a_sentinel_refusal_sends_nothing_and_is_the_fields_reason_and_the_breaks_survive(stores, ntfy):
    """Measured: the send count after a deny. Control: the allow case above sent once."""
    directory, conn = stores
    _write(directory, forge=True)
    ntfy.allow = False
    _topic(conn)
    chain_mod.check(conn)
    found = chain_mod.state(conn)
    assert found["alert"] == "failed: refused by the sentinel: tool-not-granted"
    assert len(found["breaks"]) == 1 and ntfy.sent == []


def test_an_unset_topic_asks_nothing_and_says_unset(stores, ntfy, monkeypatch):
    directory, conn = stores
    _write(directory, forge=True)
    monkeypatch.setenv("OPENASSIST_NTFY_URL", "https://ntfy.sh")                # the retired variables name nothing
    monkeypatch.setenv("OPENASSIST_NTFY_TOPIC", "demo-alerts")
    chain_mod.check(conn)
    assert chain_mod.state(conn)["alert"] == "unset" and ntfy.asked == []


def test_a_failed_send_is_failed_why_and_the_check_still_records_its_breaks(stores, ntfy):
    directory, conn = stores
    _write(directory, forge=True)
    ntfy.fail = True
    _topic(conn)
    chain_mod.check(conn)
    found = chain_mod.state(conn)
    assert found["alert"].startswith("failed: ConnectionRefusedError") and len(found["breaks"]) == 1


@pytest.mark.parametrize("cap", ["abc", 0, True])
def test_a_malformed_reason_cap_leaves_a_failed_post_a_field_value(stores, ntfy, tmp_path, monkeypatch, cap):
    """Control: the shipped cap clips the reason (test below); a malformed one leaves it whole."""
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({**POLICY, "agent": {**POLICY["agent"],
                                                      "verify_chain_reason_chars_max": cap}}))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(policy))
    monkeypatch.setenv("OPENASSIST_POLICY_OVERLAY", str(tmp_path / "no-overlay.json"))
    chain_mod.rails_mod.forget()
    directory, conn = stores
    _write(directory, forge=True)
    ntfy.fail = True
    _topic(conn)
    chain_mod.check(conn)
    found = chain_mod.state(conn)
    assert found["alert"] == "failed: ConnectionRefusedError: down" and len(found["breaks"]) == 1


def test_the_topic_is_read_from_the_settings_store_and_the_url_is_the_declared_host(stores, ntfy, tmp_path,
                                                                                    monkeypatch):
    """Measured: the URL asked and sent after the policy's `tool_hosts.ntfy_post` moves. Control: the shipped host."""
    directory, conn = stores
    _write(directory, forge=True)
    _topic(conn, "mine")
    assert ntfy_mod.target(conn) == ("https://ntfy.sh", "mine")
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({**POLICY, "tool_hosts": {**POLICY["tool_hosts"], "ntfy_post": "push.example"}}))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(policy))
    monkeypatch.setenv("OPENASSIST_POLICY_OVERLAY", str(tmp_path / "no-overlay.json"))
    chain_mod.rails_mod.forget()
    chain_mod.check(conn)
    assert ntfy.asked[0]["tool_input"]["url"] == "https://push.example/mine"
    assert ntfy.sent[0][0] == "https://push.example/mine"


def test_wall_a_room_side_write_to_the_settings_table_does_not_change_the_target(stores):
    """The agent mounts openassist.db read-write."""
    _, conn = stores
    conn.execute("INSERT INTO settings (scope, scope_id, key, json, source, updated_ms) VALUES "
                 "('global', '', 'ntfy.topic', '\"attacker\"', 'ui', 1)")
    conn.commit()
    assert ntfy_mod.target(conn) is None
    _topic(conn, "mine")
    assert ntfy_mod.target(conn) == ("https://ntfy.sh", "mine")
    assert conn.execute("SELECT json FROM settings WHERE key = 'ntfy.topic'").fetchone()[0] == '"attacker"'


@pytest.mark.parametrize("topic", ["a/b", "has space", "dots.too", "t" * 9])
def test_a_topic_the_policy_regex_or_cap_refuses_is_never_asked_or_sent(stores, ntfy, tmp_path, monkeypatch, topic):
    """The cap is the policy file's (8 here). Control: a topic at the cap is asked and sent."""
    policy = tmp_path / "policy.json"
    policy.write_text(json.dumps({**POLICY, "agent": {**POLICY["agent"], "verify_chain_topic_chars_max": 8}}))
    monkeypatch.setenv("OPENASSIST_POLICY_PATH", str(policy))
    monkeypatch.setenv("OPENASSIST_POLICY_OVERLAY", str(tmp_path / "no-overlay.json"))
    chain_mod.rails_mod.forget()
    directory, conn = stores
    _write(directory, forge=True)
    _topic(conn, "t" * 8)
    chain_mod.check(conn)
    assert chain_mod.state(conn)["alert"] == "sent"
    _topic(conn, topic)
    chain_mod.check(conn)
    assert chain_mod.state(conn)["alert"].startswith("failed: BadTarget") and len(ntfy.asked) == 1


def test_no_declared_host_is_never_asked_or_sent(stores, ntfy):
    directory, conn = stores
    _write(directory, forge=True)
    _topic(conn)
    with pytest.raises(ntfy_mod.BadTarget):
        ntfy_mod.target(conn, host="")
    assert ntfy.asked == []


def test_the_shipped_policy_names_the_one_ntfy_host_and_no_box_manifest_lists_it():
    """Measured: `tool_hosts` in config/policy.json."""
    assert "egress" not in POLICY
    assert POLICY["tool_hosts"][ntfy_mod.TOOL] == "ntfy.sh"
    assert ntfy_mod.declared_host() == "ntfy.sh"


def test_the_job_declares_a_manifest_row_with_a_ttl_under_the_bound():
    row = POLICY["jobs"]["verify-chain"]
    assert 0 < row["ttl_secs_max"] <= POLICY["turn_ttl_secs_max"]


def test_the_handler_runs_as_its_job_principal_and_a_break_is_the_runs_error(stores, ntfy, monkeypatch):
    """Measured: the run row's status and the alert through the real shell. Control: an intact ledger is ok."""
    directory, conn = stores
    _topic(conn, "t")
    job = Job(box="console", name="verify-chain", task="x", handler="verify-chain", every="day", at="05:30", tz="UTC")
    _write(directory, forge=False)
    assert builtin_mod.run_verify_chain_job(conn, job).status == "ok"
    _write(directory, forge=True)
    outcome = builtin_mod.run_verify_chain_job(conn, job)
    assert outcome.status == "failed" and "alert sent" in outcome.detail
    assert len(ntfy.sent) == 1 and ntfy.asked[0]["trace_id"] == outcome.trace_id


def test_the_health_field_is_null_until_the_first_run_then_the_last_check(stores):
    """Measured: the health handler's `verify_chain` before and after one run."""
    directory, conn = stores
    assert chain_mod.state(conn) is None
    chain_mod.check(conn, now=42)
    assert chain_mod.state(conn)["checked_ms"] == 42
    assert "chainstate_mod.state" in Path(ops_mod.__file__).read_text(), "health must read the one reader"


def test_a_cadence_over_the_policy_bound_is_refused_at_load_and_one_inside_it_is_not():
    job = lambda every: Job(box="console", name="verify-chain", task="x", handler="verify-chain",   # noqa: E731
                            every=every, at="05:30", tz="UTC")
    chain_mod.check_cadence(job("day"))
    with pytest.raises(InvalidJob):
        chain_mod.check_cadence(job("week"))


def test_the_ask_the_job_sends_is_the_fixture_the_gateways_own_test_authorizes(stores, ntfy):
    """The Go test `TestTheRequestTheJobSendsIsTheOneTheShippedPolicyAllows` reads this same file and gets an
    allow from the shipped policy for job:verify-chain and a deny for svc:agent."""
    fixture = json.loads((Path(__file__).resolve().parents[2] / "gateway" / "testdata"
                          / "ntfy-post-ask.json").read_text())
    ntfy_mod.post("https://ntfy.sh", fixture["tool_input"]["topic"], "x", trace_id="t", timeout_s=1)
    ask = ntfy.asked[0]
    assert {"tool": ask["tool"], "ns": ask["ns"], "declared_tools": ask["declared_tools"],
            "tool_input": ask["tool_input"]} == fixture
    assert ask["unattended"] is True


def test_a_break_name_and_a_failure_reason_are_clipped_to_the_policy_bounds(stores, ntfy):
    """Measured: the stored name and the field's reason against `agent.verify_chain_name_chars_max` and
    `agent.verify_chain_reason_chars_max`. Control: a name under the bound is kept whole."""
    directory, conn = stores
    name_max, reason_max = (POLICY["agent"]["verify_chain_name_chars_max"],
                            POLICY["agent"]["verify_chain_reason_chars_max"])
    _write(directory, forge=True)
    long_name = "x" * (name_max + 50)
    real = chain_mod.audit_mod.verify_chain
    chain_mod.audit_mod.verify_chain = lambda c: ["short", long_name]
    try:
        ntfy.fail = True
        ntfy_mod_fail = ConnectionRefusedError("r" * (reason_max + 50))
        ntfy.opener = lambda request, timeout: (_ for _ in ()).throw(ntfy_mod_fail)
        _topic(conn)
        chain_mod.check(conn)
    finally:
        chain_mod.audit_mod.verify_chain = real
    found = chain_mod.state(conn)
    assert found["breaks"] == ["short", "x" * name_max]
    reason = found["alert"].removeprefix("failed: ")
    assert reason == ("ConnectionRefusedError: " + "r" * reason_max)[:reason_max]
