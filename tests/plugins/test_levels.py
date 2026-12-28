"""The levels a plugin's card offers before the provider's screen."""

from __future__ import annotations

import ast
from pathlib import Path

from core.plugins.domain import levels

CONSENT = (
    {"id": "read", "name": "Read", "means": "reads", "scopes": ["a", "x"]},
    {"id": "drafts", "name": "Draft", "means": "drafts", "scopes": ["a", "b", "x"]},
    {"id": "send", "name": "Send", "means": "sends", "scopes": ["a", "b", "c", "x"]},
)


def test_the_levels_are_the_consents_cut_to_the_card_narrowest_first():
    got = levels.offered(CONSENT, ["a", "b", "c"])
    assert [(row["id"], row["scopes"]) for row in got] == [("read", ["a"]), ("drafts", ["a", "b"]), ("send", ["a", "b", "c"])]
    assert got[0]["name"] == "Read" and got[0]["means"] == "reads"


def test_levels_that_collapse_once_cut_are_one_and_a_card_with_fewer_than_two_offers_none():
    assert [row["id"] for row in levels.offered(CONSENT, ["a", "b"])] == ["read", "drafts"], "send cut to the card is drafts: one level"
    assert levels.offered(CONSENT, ["a"]) == [], "everything cut to `a` is one level: nothing to choose"
    assert levels.offered(CONSENT, ["z"]) == [] and levels.offered((), ["a", "b"]) == []


def test_a_card_that_lacks_part_of_the_floor_offers_no_level_since_the_vendor_door_would_refuse_every_one():
    """hostd refuses a sign-in for part of the card that leaves out the consent's required scopes, so a level cut to a card without one of them is an offer that cannot be taken."""
    assert [row["id"] for row in levels.offered(CONSENT, ["a", "b", "c", "x"], floor=["x"])] == ["read", "drafts", "send"]
    assert levels.offered(CONSENT, ["a", "b", "c"], floor=["x"]) == []
    assert levels.scopes_of(CONSENT, ["a", "b", "c"], "drafts", floor=["x"]) is None
    assert levels.scopes_of(CONSENT, ["a", "b", "c", "x"], "drafts", floor=["x"]) == ["a", "b", "x"]


def test_a_level_is_found_by_its_id_among_those_offered():
    assert levels.scopes_of(CONSENT, ["a", "b", "c"], "drafts") == ["a", "b"]
    assert levels.scopes_of(CONSENT, ["a", "b", "c"], "admin") is None
    assert levels.scopes_of(CONSENT, ["a"], "read") is None, "a card that offers no choice offers no level"


def test_the_plugin_domain_does_not_import_the_connectors():
    """The edge is the caller's: `levels` takes what it is given."""
    tree = ast.parse(Path(levels.__file__).read_text(encoding="utf-8"))
    imported = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.module} | {alias.name for node in ast.walk(tree) if isinstance(node, ast.Import) for alias in node.names}
    assert not {name for name in imported if name.startswith("core.plugins.connectors")}
