"""Proves `@attack(id)` (`tests/security/attacks.py`) against a real, isolated pytest run —
`pytester` rather than a direct call, because the property under test is pytest's own
xfail(strict=True) bookkeeping, which a direct function call never exercises.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

# Imported here so the in-process inner pytest runs resolve this exact module from sys.modules.
from tests.security import attacks as attacks_mod

assert attacks_mod.attack  # the import above is load-bearing; silence an unused-import linter


def _write_catalogue(pytester, monkeypatch, **entries: str) -> None:
    """One attack per `id=status` kwarg, the rest of the row filled with placeholder data the schema itself does not care about."""
    attacks = [
        {
            "id": id_,
            "title": "fixture",
            "severity": "low",
            "origin": "design-review",
            "position": "box",
            "control": "fixture",
            "status": status,
            "walls": ["fixture"],
        }
        for id_, status in entries.items()
    ]
    path = pytester.path / "fixture_catalogue.json"
    path.write_text(json.dumps({"version": 1, "attacks": attacks}))
    monkeypatch.setattr(attacks_mod, "DEFAULT_CATALOGUE", Path(path))


@pytest.mark.parametrize("status, decorated, body, outcome", [
    pytest.param("closed", "case", 'assert False, "the control stopped holding"', {"failed": 1},
                 id="a-closed-case-that-fails-is-caught"),
    pytest.param("hole", "case", "pass", {"failed": 1}, id="a-hole-case-that-passes-is-caught"),
    pytest.param("closed", "case", "pass", {"passed": 1}, id="a-closed-case-that-holds-runs-clean"),
    pytest.param("hole", "case", 'assert False, "the attacker still gets through today"', {"xfailed": 1},
                 id="a-hole-case-that-still-holds-is-xfailed"),
    pytest.param("planned", "case", "pass", {"errors": 1}, id="a-planned-id-is-a-collection-error"),
    pytest.param("closed", "no-such-id", "pass", {"errors": 1}, id="an-unknown-id-is-a-collection-error"),
])
def test_attack_turns_the_catalogue_status_into_the_pytest_outcome(pytester, monkeypatch, status, decorated,
                                                                   body, outcome):
    _write_catalogue(pytester, monkeypatch, case=status)
    pytester.makepyfile(f"""
        from tests.security.attacks import attack

        @attack("{decorated}")
        def test_it():
            {body}
    """)
    pytester.runpytest_inprocess().assert_outcomes(**outcome)
