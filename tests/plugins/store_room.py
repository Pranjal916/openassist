"""A plugin of the store and a checked list, in an instance's policy directory, for the tests of hostd's room start."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

from core.plugins.adapters import checked, policystore
from core.plugins.app import roomspec
from core.plugins.domain.canonical import seal
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import WorkloadSpec
from core.security import vault as vault_mod
from hostd.secrets import ROOM_SECRET_MOUNT
from tests.plugins import widgets
from tests.plugins.catalog import lay

#: What the owner typed for `widgets-token`, and for a second room secret the spec does not name.
VALUES = {"widgets-token": "typed-value-of-the-token-not-real", "other-token": "typed-value-of-another-not-real"}
SETTINGS = {"tools": {"get_me": "allow", "create_issue": "ask", "search_code": "off"}, "tier_override": None, "runtime": None,
            "files": []}


@dataclass
class World:
    root: Path

    @property
    def store(self) -> policystore.PolicyStore:
        return policystore.files(self.root / "policy")

    def install(self, name: str = "widgets", *, settings: dict[str, Any] | None = None, **change: Any) -> roomspec.PluginRoom:
        """`widgets` as the console writes it: its spec sealed with its own digest. `change` edits the spec before it is sealed.
        Answers the room it makes, which is an error for a spec that makes none: `write` is for those."""
        spec, loaded = self.write(name, settings=settings, **change)
        return roomspec.stored_room(spec, widgets.TOOLS, loaded)

    def write(self, name: str = "widgets", *, settings: dict[str, Any] | None = None,
              **change: Any) -> tuple[WorkloadSpec, Settings]:
        spec = seal(WorkloadSpec.from_dict({**widgets.spec_dict(name), **change}))
        loaded = Settings.from_dict(settings or SETTINGS)
        held = self.store.read(name)
        self.store.install(spec, widgets.TOOLS, loaded, rev=held.rev if held else None)
        return spec, loaded

    def list_plugins(self, *entries: dict[str, Any]) -> None:
        """Write the checked list hostd ships with."""
        lay(self.root / "checked", *entries)

    def listed(self, name: str = "widgets") -> roomspec.PluginRoom:
        """The install room of an entry of the list as it stands."""
        found = checked.load()[name]
        return roomspec.install_room(found.entry, found.source_digest)


@pytest.fixture
def world(tmp_path, monkeypatch) -> World:
    monkeypatch.setenv("OPENASSIST_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("OPENASSIST_POLICY_DIR", str(tmp_path / "policy"))
    for var in ("OPENASSIST_GOOGLE_CLIENT_ID", "OPENASSIST_GOOGLE_CLIENT_SECRET"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setattr(checked, "path", lambda: tmp_path / "checked")
    made = World(tmp_path)
    made.list_plugins()
    return made


@pytest.fixture
def held(world, monkeypatch):
    """The real encrypted store holding two typed room secrets, with every read counted."""
    for name, value in VALUES.items():
        vault_mod.LocalEncryptedStore().put(ROOM_SECRET_MOUNT, name, {"value": value})
    reads: list[tuple[str, str]] = []
    real = vault_mod.LocalEncryptedStore.get

    def counted(self, mount, path):
        reads.append((mount, path))
        return real(self, mount, path)

    monkeypatch.setattr(vault_mod.LocalEncryptedStore, "get", counted)
    return reads
