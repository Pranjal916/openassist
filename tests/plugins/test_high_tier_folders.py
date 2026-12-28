"""A high tier's folders are read-only (`docs/specs/plugins.md`): the plugin store."""

from __future__ import annotations

import json

import pytest

from core.plugins.adapters import policystore
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import FsMode, WorkloadSpec
from tests.plugins import widgets
from tests.plugins.test_policy_store import reseal

FILE = {"path": "/data", "host_dir": "/Users/example/documents"}


def spec_at(tier: str, ceiling: str = "rw") -> WorkloadSpec:
    return WorkloadSpec.from_dict({**widgets.spec_dict(), "tier": tier, "capabilities": {"memory": "none", "files": [{"path": "/data", "mode": ceiling}]}})


def settings_with(*files: dict) -> Settings:
    return Settings.from_dict({**widgets.SETTINGS, "files": list(files)})


@pytest.fixture
def store(tmp_path):
    return policystore.files(tmp_path)


def installed(store, tier: str, *files: dict, ceiling: str = "rw") -> None:
    store.install(spec_at(tier, ceiling), widgets.TOOLS, settings_with(*files), rev=None)


def modes(store) -> list[FsMode | None]:
    held = store.read("widgets")
    assert held is not None
    return [folder.mode for folder in held.settings.files]


def test_a_high_tier_plugin_is_refused_a_read_write_folder_and_the_refusal_names_the_tier(store):
    with pytest.raises(ValueError, match="high"):
        installed(store, "high", {**FILE, "mode": "rw"})
    assert store.names() == (), "nothing was written"


def test_the_refusal_is_the_stores_typed_refusal_and_a_sentence_for_the_owner(store):
    """A caller that maps the store's refusals to the owner's screen (the settings route) names `SettingsRefused`."""
    installed(store, "high", {**FILE, "mode": "ro"})
    held = store.read("widgets")
    with pytest.raises(policystore.SettingsRefused) as refused:
        store.flip("widgets", settings_with({**FILE, "mode": "rw"}), rev=held.rev)
    assert isinstance(refused.value, ValueError)
    assert str(refused.value) == "/data cannot be read-write: widgets is on the high tier, whose folders are read-only."
    with pytest.raises(policystore.SettingsRefused, match="cannot widen"):
        installed(store, "medium", {**FILE, "mode": "rw"}, ceiling="ro")


def test_a_high_tier_plugin_that_is_installed_is_refused_a_read_write_folder_on_a_settings_write_and_keeps_its_settings(store):
    installed(store, "high", {**FILE, "mode": "ro"})
    held = store.read("widgets")
    before = (store.root / "widgets" / "settings.json").read_bytes()
    with pytest.raises(ValueError, match="high"):
        store.flip("widgets", settings_with({**FILE, "mode": "rw"}), rev=held.rev)
    assert (store.root / "widgets" / "settings.json").read_bytes() == before


def test_an_absent_mode_is_written_as_read_only_on_a_high_tier_in_the_file_and_not_only_in_memory(store):
    installed(store, "high", FILE)
    assert modes(store) == [FsMode.RO]
    written = json.loads((store.root / "widgets" / "settings.json").read_text())["body"]["files"]
    assert written == [{**FILE, "mode": "ro"}]
    held = store.read("widgets")
    store.flip("widgets", settings_with(FILE), rev=held.rev)
    assert modes(store) == [FsMode.RO]


def test_a_high_tier_plugin_takes_a_read_only_folder(store):
    installed(store, "high", {**FILE, "mode": "ro"})
    assert modes(store) == [FsMode.RO]


@pytest.mark.parametrize("tier", ["low", "medium"])
def test_a_low_or_medium_tier_keeps_its_declared_ceiling(store, tier):
    installed(store, tier, {**FILE, "mode": "rw"})
    assert modes(store) == [FsMode.RW]
    held = store.read("widgets")
    store.flip("widgets", settings_with(FILE), rev=held.rev)
    assert modes(store) == [None], "an absent mode is the ceiling, as the broker reads it"


def test_a_folder_wider_than_the_declared_ceiling_is_still_refused_on_every_tier(store):
    for tier in ("low", "medium", "high"):
        with pytest.raises(ValueError, match="read-only"):
            installed(store, tier, {**FILE, "mode": "rw"}, ceiling="ro")


def test_a_high_tier_settings_file_that_leaves_the_mode_out_is_read_as_read_only_and_stays_on(store):
    """A store written before the rule existed holds mode-less folders."""
    installed(store, "high", {**FILE, "mode": "ro"})
    reseal(store, "widgets", "settings", lambda body: {**body, "files": [FILE]})
    held = store.read("widgets")
    assert held is not None
    assert [folder.mode for folder in held.settings.files] == [FsMode.RO]
    store.flip("widgets", held.settings, rev=held.rev)
    assert modes(store) == [FsMode.RO]
    written = json.loads((store.root / "widgets" / "settings.json").read_text())["body"]["files"]
    assert written == [{**FILE, "mode": "ro"}]


def test_a_high_tier_settings_file_that_holds_a_read_write_folder_is_off(store):
    """The rule is not one a read can apply for the owner."""
    installed(store, "high", {**FILE, "mode": "ro"})
    reseal(store, "widgets", "settings", lambda body: {**body, "files": [{**FILE, "mode": "rw"}]})
    assert store.read("widgets") is None
    assert store.names() == ("widgets",)


def overridden(tier: str | None, *files: dict) -> Settings:
    return Settings.from_dict({**widgets.SETTINGS, "tier_override": tier, "files": list(files)})


def test_the_rule_is_the_tier_in_force_so_an_override_lowering_a_high_tier_lets_a_folder_be_read_write(store):
    installed(store, "high", {**FILE, "mode": "ro"})
    held = store.read("widgets")
    store.flip("widgets", overridden("medium", {**FILE, "mode": "rw"}), rev=held.rev)
    assert modes(store) == [FsMode.RW]
    held = store.read("widgets")
    with pytest.raises(policystore.SettingsRefused, match="high"):
        store.flip("widgets", overridden(None, {**FILE, "mode": "rw"}), rev=held.rev)


def test_an_override_raising_a_tier_to_high_refuses_a_read_write_folder_and_writes_an_absent_mode_as_ro(store):
    installed(store, "medium", {**FILE, "mode": "rw"})
    held = store.read("widgets")
    with pytest.raises(policystore.SettingsRefused, match="high"):
        store.flip("widgets", overridden("high", {**FILE, "mode": "rw"}), rev=held.rev)
    store.flip("widgets", overridden("high", FILE), rev=held.rev)
    assert modes(store) == [FsMode.RO]
