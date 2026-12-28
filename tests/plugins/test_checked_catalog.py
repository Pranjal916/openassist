"""The shipped checked catalog's layout (`config/plugins/checked/README.md`): one file per entry."""

from __future__ import annotations

import json

from core.plugins.adapters import checked
from core.workload import catalog


def test_every_shipped_entry_is_a_file_of_its_own_named_after_it():
    files = sorted(checked.path().glob("*.json"))
    entries = [file for file in files if not file.name.startswith("_")]
    assert entries, "the catalog ships entries"
    for file in entries:
        assert json.loads(file.read_text(encoding="utf-8"))["name"] == file.stem, f"{file.name} holds another entry's name"
    assert {file.name for file in files} - {file.name for file in entries} <= {catalog.SPACES}
    assert sorted(checked.load()) == [file.stem for file in entries]


def test_the_catalog_rules_are_written_beside_it():
    rules = (checked.path() / "README.md").read_text(encoding="utf-8")
    assert "Listed is not audited" in rules and "not for the server's code" in rules
    for rule in ("Exact pin", "One entry per PR", "A bump is a new PR", "Declared reach must match the server"):
        assert rule in rules


def test_the_default_catalog_is_what_anyone_can_run_and_this_tree_ships_no_pack():
    """An entry that reaches the owner's own network (`lan`) works only where that service runs; none is shipped, so every entry is the default."""
    packed = catalog.packed()
    assert sorted(set(checked.load()) - set(packed)) == ["browser", "documents", "filesystem", "github", "google-workspace", "obsidian"]
    assert packed == {}


def test_a_pack_is_read_from_lan_and_a_shape_it_cannot_read_is_in_none():
    assert catalog.pack({"block": {"servers": {"a": {"lan": [{"host": "x"}]}}}}) == catalog.HOMELAB
    assert catalog.pack({"block": {"servers": {"a": {"lan": []}, "b": {}}}}) is None
    for odd in (None, [], {"block": []}, {"block": {"servers": []}}, {"block": {"servers": {"a": "lan"}}}):
        assert catalog.pack(odd) is None


def test_the_rules_say_how_a_pack_is_told():
    assert "homelab pack" in (checked.path() / "README.md").read_text(encoding="utf-8")
