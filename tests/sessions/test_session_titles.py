"""What a conversation may be called — the rules, exercised directly."""

from __future__ import annotations

import pytest

from core.sessions import titles as mod


@pytest.mark.parametrize("said, expected", [
    ("what did I spend on groceries last week?",
     "what did I spend on groceries last week?"),
    # The defect this sanitiser was written for: the rail was showing markdown as names.
    ("### Task: audit the gateway policy", "Task: audit the gateway policy"),
    ("> quoted opener", "quoted opener"),
    ("- a bullet", "a bullet"),
    ("1. a numbered line", "a numbered line"),
    # A bare fence leaves nothing, so the NEXT line names the conversation rather than an
    # empty string. This is the branch a one-line implementation would have missed.
    ("```\nSELECT * FROM events\n```", "SELECT * FROM events"),
    # Whitespace collapses; a `#` mid-sentence is a word and stays.
    ("two   spaces  and a # inside", "two spaces and a # inside"),
    ("", ""),
])
def test_the_first_line_becomes_a_label_without_its_markup(said: str, expected: str):
    assert mod.title_from(said) == expected


def test_a_long_line_is_truncated_and_says_so():
    got = mod.title_from("x" * 400)
    assert got.endswith("…") and len(got) == 61, got


def test_the_limit_is_an_argument_and_not_a_constant_in_two_places():
    assert mod.title_from("abcdefghij", limit=4) == "abcd…"


def test_this_module_knows_nothing_about_the_store():
    """The seam, asserted rather than promised."""
    import ast
    from pathlib import Path

    # THE IMPORTS, not the prose.
    tree = ast.parse(Path(mod.__file__).read_text(encoding="utf-8"))
    imported = {
        name.name for node in ast.walk(tree) if isinstance(node, ast.Import)
        for name in node.names
    } | {
        node.module or "" for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)
    }
    assert imported == {"__future__", "re"}, f'titles.py grew a dependency: {sorted(imported)}. It exists to have none'


@pytest.mark.parametrize("title, thin", [
    ("hi", True), ("Hi!", True), ("hello there", True), ("thanks", True), ("", True), ("?", True),
    ("Kubernetes", False), ("taxes", False), ("hi, can you check my taxes?", False), ("how do git refs work?", False),
])
def test_a_name_that_names_nothing_is_thin(title: str, thin: bool):
    assert mod.is_thin(title) is thin


def test_the_name_is_the_first_message_that_says_something():
    assert mod.title_of(["hi", "ok", "## How do git refs work?"]) == "How do git refs work?"
    assert mod.title_of(["hi", "thanks"]) == "hi"
    assert mod.title_of([]) == ""
