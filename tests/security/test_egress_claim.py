"""What security.md says the web exit holds is what the sentinel does."""

from __future__ import annotations

import json
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
SECURITY = (REPO / "SECURITY.md").read_text(encoding="utf-8")


def test_the_web_exit_does_not_claim_what_the_sentinel_never_did():
    assert "No fetch carries a query string that was not handed over on an approved" not in SECURITY


def test_the_claim_about_unissued_addresses_names_a_wall_the_gateway_has_and_a_mode_the_policy_ships():
    claim = re.search(r"`fetch-url-not-issued`, rt-06,\s+`(Test\w+)`", SECURITY)
    assert claim, "SECURITY.md names the rule and the test that holds the claim"
    walls = "".join(path.read_text(encoding="utf-8") for path in (REPO / "gateway/internal").rglob("*_test.go"))
    assert f"func {claim.group(1)}(" in walls
    policy = json.loads((REPO / "config/policy.json").read_text(encoding="utf-8"))
    assert policy["handles"]["mode"] == "ask", "the claim is about the mode that asks"
