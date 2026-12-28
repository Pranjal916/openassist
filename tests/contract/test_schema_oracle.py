"""The schema oracle raises on a keyword it does not implement, so a schema in `contracts/` cannot
gain a rule the checker silently skips.
"""

from __future__ import annotations

import pytest

from tests.contract.schema_oracle import violations


def test_the_oracle_raises_on_a_keyword_it_does_not_implement():
    with pytest.raises(NotImplementedError):
        violations(1, {"multipleOf": 2}, {})


def test_a_sibling_ref_is_read_from_contracts_and_its_own_refs_resolve_inside_it():
    """`capabilities` refs `#/$defs/fsEntry` inside `workload-spec.schema.json`, which the referring schema does not have."""
    ref = {"$ref": "workload-spec.schema.json#/$defs/capabilities"}
    assert violations({"files": [{"path": "/data", "mode": "ro"}]}, ref, {}) == []
    assert violations({"files": [{"path": "/data", "mode": "rwx"}]}, ref, {})


@pytest.mark.parametrize("ref", [
    "https://example.com/plugin.schema.json#/$defs/x", "../config/policy.json#/x", "vectors/plugin.json#/accept", "//example.com/a.schema.json"])
def test_a_ref_to_anything_but_a_sibling_schema_is_refused(ref):
    with pytest.raises(ValueError, match="sibling"):
        violations({}, {"$ref": ref}, {})


def test_max_items_and_unique_items():
    assert violations([1, 2, 3], {"maxItems": 2}, {}) and not violations([1, 2], {"maxItems": 2}, {})
    assert violations(["a", "a"], {"uniqueItems": True}, {}) and not violations(["a", "b"], {"uniqueItems": True}, {})
    assert not violations([1, True], {"uniqueItems": True}, {})


def test_a_pattern_ends_where_the_text_does_as_in_ecma():
    """Python's `$` also matches before a last newline; an editor's does not, and neither does the oracle's."""
    assert violations("name\n", {"pattern": "^[a-z]+$"}, {})
    assert violations("ab\n", {"pattern": "^(?=[a-z]{1,3}$)[a-z]+\n$"}, {})
    assert not violations("name", {"pattern": "^[a-z$]+$"}, {}) and not violations("a$", {"pattern": "^[a-z$]+$"}, {})
