"""A manifest job (`verify-chain`, `security-reader`) runs under its own minted principal."""

from __future__ import annotations

import pytest

from core.jobs import builtin as builtin_mod
from core.security import gateway_client, turn as turn_mod
from core.jobs.scheduler.schedule import Job
from tests.doubles import fresh_db
from tests.security.attacks import attack

STANDING = "standing-bearer"


@pytest.fixture
def wire(tmp_path, monkeypatch):
    monkeypatch.setenv("OPENASSIST_GATEWAY_TOKEN", STANDING)
    conn = fresh_db(tmp_path / "m.db")
    seen = {"authorize": [], "begin": [], "end": []}

    def turn_post(path, body, *, bearer, timeout_s=5.0):
        seen["begin" if path == "/turns/begin" else "end"].append((body, bearer))
        return seen.get("mint", {"capability": "cap-job-chain"}) if path == "/turns/begin" else {}

    def gw_post(path, body, timeout_s, **kw):
        seen["authorize"].append(kw.get("bearer"))
        return {"version": 1, "decision": "deny", "rule": "x", "reason": "x"}

    monkeypatch.setattr(turn_mod, "_post", turn_post)
    monkeypatch.setattr(gateway_client, "_post", gw_post)

    def ask_once(conn, trace_id):
        gateway_client.authorize(trace_id=trace_id, span_id="s", ns="memory", tool="recall_output", tool_input={}, unattended=True)
        return "asked"

    seen["work"] = ask_once
    yield conn, seen
    conn.close()


def _job(name):
    return Job(box="console", name=name, task=name, handler=name, every="day", at="03:00", tz="UTC")


@attack("idn-09")
def test_a_manifest_job_asks_the_gateway_under_its_job_capability_not_the_standing_bearer(wire):
    conn, seen = wire
    outcome = builtin_mod._run_maintenance_job(conn, _job("verify-chain"), work=seen["work"])
    assert outcome.status == "ok"
    assert seen["authorize"] == ["cap-job-chain"]
    assert STANDING not in seen["authorize"]
    assert seen["begin"][0][0]["job"] == "verify-chain" and seen["begin"][0][1] == STANDING
    assert [b["trace_id"] for b, _ in seen["end"]] == [outcome.trace_id]


@attack("idn-09")
def test_a_failed_job_mint_fails_the_job_and_never_reads_on_the_standing_bearer(wire):
    conn, seen = wire
    seen["mint"] = {"error": "gateway down"}
    outcome = builtin_mod._run_maintenance_job(conn, _job("security-reader"), work=seen["work"])
    assert outcome.status == "failed"
    assert "standing bearer" in outcome.detail and "gateway down" in outcome.detail
    assert seen["authorize"] == []
    assert seen["end"] == []


def test_a_job_the_policy_does_not_list_is_unchanged(wire):
    conn, seen = wire
    outcome = builtin_mod._run_maintenance_job(conn, _job("not-in-the-manifest"),
                                               work=lambda c, t: "done")
    assert outcome.status == "ok"
    assert seen["begin"] == [] and seen["end"] == []


def test_the_job_mint_asks_for_one_attempt_the_scheduler_waits_for_plus_a_minute_else_the_manifest_ttl(wire):
    """A handler's caps hold the default 600 s wall clock, which nothing enforces on its work."""
    from types import SimpleNamespace

    conn, seen = wire
    job = _job("verify-chain")
    assert job.to_caps().max_wall_clock_s == 600.0 and job.attempt_s() == 1800.0, "control: the cap alone is the shorter number"
    builtin_mod._run_maintenance_job(conn, job, work=seen["work"])
    assert seen["begin"][0][0]["ttl_s"] == job.attempt_s() + 60.0 == job.capability_s()
    builtin_mod._run_maintenance_job(
        conn, SimpleNamespace(name="security-reader", tier="cheap", task="x"), work=lambda c, t: "ok")
    assert seen["begin"][1][0]["ttl_s"] == 1860.0
