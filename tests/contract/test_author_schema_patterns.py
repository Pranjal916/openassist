"""Every `pattern` of the author and operator schemas reads the same in an editor's ECMA engine as
in Python's `re`.
"""

from __future__ import annotations

import re
from typing import Any

import pytest

from tests.contract.schema_oracle import load

SCHEMAS = ("plugin.schema.json", "permissions.schema.json", "space.schema.json", "checked-list.schema.json", "providers.schema.json", "policy.schema.json")
_ESCAPES = {"x": re.compile(r"[0-9a-fA-F]{2}"), "u": re.compile(r"[0-9a-fA-F]{4}")}
_PLAIN = set("\\^$.|?*+()[]{}/-_:@=!,<>#'\"~&% ")


def _patterns(node: Any) -> list[str]:
    if isinstance(node, dict):
        return [*([node["pattern"]] if isinstance(node.get("pattern"), str) else []), *(p for v in node.values() for p in _patterns(v))]
    if isinstance(node, list):
        return [p for v in node for p in _patterns(v)]
    return []


def problems(pattern: str) -> list[str]:
    """What keeps `pattern` from reading the same in ECMA and Python, or nothing."""
    found = [] if pattern.startswith("^") and pattern.endswith("$") and not pattern.endswith("\\$") else ["not anchored at both ends"]
    in_class, i = False, 0
    while i < len(pattern):
        char = pattern[i]
        if char == "\\":
            follower = pattern[i + 1:i + 2]
            if follower in _ESCAPES:
                if not _ESCAPES[follower].match(pattern, i + 2):
                    found.append(f"\\{follower} not at full width")
            elif follower.isalnum():
                found.append(f"\\{follower}")
            elif follower not in _PLAIN:
                found.append(f"escaped {follower!r}")
            i += 2
            continue
        if char == "[":
            in_class = True
        elif char == "]":
            in_class = False
        elif not in_class:
            if char == ".":
                found.append(". outside a class")
            elif char == "(" and pattern.startswith("(?", i) and not pattern.startswith(("(?:", "(?=", "(?!"), i):
                found.append(pattern[i:i + 3])
            elif char in "*+?}" and pattern[i + 1:i + 2] == "+":
                found.append("possessive count")
        i += 1
    return found


@pytest.mark.parametrize("name", SCHEMAS)
def test_every_pattern_reads_the_same_in_ecma_and_python(name):
    bad = {pattern: found for pattern in _patterns(load(name)) if (found := problems(pattern))}
    assert bad == {}


@pytest.mark.parametrize(("pattern", "why"), [
    ("[a-z]+", "not anchored"), ("^\\s+$", "\\s"), ("^a.b$", ". outside"), ("^(?i)a$", "(?i"), ("^(?<=a)b$", "(?<"),
    ("^\\x1$", "full width"), ("^a++$", "possessive"), ("^\\d$", "\\d")])
def test_the_check_finds_each_unportable_form(pattern, why):
    assert any(why in found for found in problems(pattern))
