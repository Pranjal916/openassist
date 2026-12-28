"""What the box lane and Home Assistant left behind stays gone where its return would open a door."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from core import sandbox

ROOT = Path(__file__).resolve().parents[2]
POLICY = json.loads((ROOT / "config" / "policy.json").read_text(encoding="utf-8"))


def test_the_box_driver_is_not_a_driver_and_naming_it_refuses(monkeypatch):
    assert sandbox.DRIVERS == ("compose", "host")
    monkeypatch.setenv(sandbox.DRIVER_ENV, "box")
    with pytest.raises(sandbox.SandboxConfigError, match="OPENASSIST_SANDBOX_DRIVER"):
        sandbox.validate()
    monkeypatch.setenv(sandbox.DRIVER_ENV, "compose")
    sandbox.validate()                                                    # control


def test_the_policy_names_no_tool_the_box_lane_served_and_no_home_assistant_host():
    names = {*POLICY["allow"], *POLICY["irreversible_tools"]}
    assert not names & {"promote", "request_box_host"}
    assert "ha.home" not in POLICY["egress_allowlist"] and "api.anthropic.com" in POLICY["egress_allowlist"]


def test_the_policy_grants_no_route_to_a_party_the_hop_table_no_longer_has():
    sentinel, vault = POLICY["services"]["sentinel"], POLICY["services"]["vault"]
    assert "boxd" not in sentinel and "edge" not in vault
    granted = [route for routes in sentinel.values() for route in routes]
    assert not [route for route in granted if route.startswith(("/v1/box", "/boxes", "/v1/port1024"))]
    table = (ROOT / "deploy" / "uids.table").read_text(encoding="utf-8")
    rows = [line.split() for line in table.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    assert not [row for row in rows if any("boxd" in word for word in row)]
    assert any(row[:4] == ["hop", "agent", "sentinel", "unix"] for row in rows)  # control: the table is read
