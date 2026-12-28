"""Core posts a plugin's numbers as written and the sentinel spells them (`policy.numberText`, held to the fixture by
`gateway/internal/policy/scalar_text_lockstep_test.go`)."""

import json
from pathlib import Path

from core.security import turn

FIXTURE = Path(__file__).resolve().parents[2] / "gateway" / "testdata" / "scalar-text.json"
CASES = json.loads(FIXTURE.read_text())["cases"]


def test_every_number_is_posted_as_written_and_every_boolean_as_its_text():
    assert len(CASES) >= 50, "a fixture that has shrunk pins nothing"
    for case in CASES:
        posted = turn.answer_strings('{"value": ' + case["raw"] + "}")
        boolean = case["raw"] in ("true", "false")
        assert posted == (([case["text"]], []) if boolean else ([], [case["raw"]])), case["raw"]


def test_a_constant_json_has_no_literal_for_is_not_posted():
    for raw in ("NaN", "Infinity", "-Infinity"):
        assert turn.answer_strings('{"value": ' + raw + "}") == ([], []), raw
