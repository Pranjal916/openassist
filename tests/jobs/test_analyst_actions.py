"""Wall W5 on the Analyst tab: every rule the analyst files either has a button that is a link to a page that exists."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TABLE = (ROOT / "frontend/src/surfaces/activity/findingActions.ts").read_text(encoding="utf-8")
RULES = (ROOT / "core/jobs/analyst_rules.py").read_text(encoding="utf-8")
ROUTES = (ROOT / "frontend/src/surfaces/index.ts").read_text(encoding="utf-8")


def _rules_filed() -> set[str]:
    return set(re.findall(r'Finding\(\s*"([a-z][a-z-]+)"', RULES))


def _actions() -> dict[str, str]:
    body = TABLE.split("export const ACTIONS", 1)[1].split("};", 1)[0]
    return dict(re.findall(r'"([a-z-]+)": \{ label: "[^"]+", to: "([^"]+)" \}', body))


def _notes() -> set[str]:
    body = TABLE.split("export const NOTES", 1)[1].split("];", 1)[0]
    return set(re.findall(r'"([a-z-]+)"', body))


def test_every_rule_the_analyst_files_is_decided_here_as_a_link_or_a_summary():
    filed = _rules_filed()
    assert len(filed) >= 12, f"the scan found too few rules to mean anything: {sorted(filed)}"
    decided = set(_actions()) | _notes()
    assert filed <= decided, f"rules with no decision on the Analyst tab: {sorted(filed - decided)}"
    assert not set(_actions()) & _notes(), "a rule is a summary or it has a button, not both"
    assert decided <= filed, f"the table names rules the analyst does not file: {sorted(decided - filed)}"


def test_every_button_goes_to_a_page_the_app_draws():
    paths = set(re.findall(r'path: "(/[a-z/]*)"', ROUTES))
    for rule, to in _actions().items():
        door = "/" + to.strip("/").split("/")[0]
        assert door in paths, f"{rule} points at {to}, which no route in surfaces/index.ts draws"


def test_no_button_writes_anything():
    """A finding's button is a `to`, never a call: the table has no method, no body and no handler."""
    assert not re.search(r"\b(method|body|fetch|api\()", TABLE.split("export const ACTIONS", 1)[1].split("/** The action for a finding", 1)[0])
