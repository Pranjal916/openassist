"""The Agent Skills spec's two small grammars: a skill's name (lowercase letters, digits and single hyphens, none at either end) and its tool list
(`allowed-tools`, space-separated; `tools:` stays the comma-separated alias)."""

from __future__ import annotations

import pytest

from core.skills import frontmatter
from core.skills.registry import NAME_OK


@pytest.mark.parametrize("name", ["a", "a-b", "pdf-tools", "a1-2b", "x" * 64])
def test_a_name_of_letters_digits_and_single_hyphens_is_one(name):
    assert NAME_OK.match(name)


@pytest.mark.parametrize("name", ["a-", "a--b", "-a", "", "A", "a_b", "a b", "x" * 65, "a.b", "a/b"])
def test_a_trailing_or_doubled_hyphen_or_any_other_character_is_not_a_name(name):
    assert not NAME_OK.match(name)


def _tools(front: str):
    return frontmatter.declared_tools(f"---\nname: x\ndescription: d\n{front}---\n\nbody\n", where="x")


def test_allowed_tools_is_the_specs_space_separated_list_and_tools_stays_a_comma_separated_alias():
    assert _tools("allowed-tools: memory_search memory_read\n") == ("memory_search", "memory_read")
    assert _tools("tools: memory_search, memory_read\n") == ("memory_search", "memory_read")
    assert _tools("") is None


def test_a_skill_that_sets_both_spellings_is_refused_rather_than_read_as_one_of_them():
    with pytest.raises(ValueError, match="both"):
        _tools("allowed-tools: a\ntools: b\n")


def test_an_allowed_tools_value_that_is_not_a_string_is_refused_like_tools_is():
    with pytest.raises(ValueError, match="allowed-tools.*must be"):
        _tools("allowed-tools:\n  - memory_read\n")
