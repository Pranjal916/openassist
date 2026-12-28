"""The plugin store and checked list behind the rooms' `Plugins` port, read by the broker; here so `core.rooms` imports no plugin module.

The store is read through `policystore` on the broker's read-only mount: missing, torn or off-hash files are no plugin, and a spec must
match its own digest. The list is `config/plugins/checked/` from the image; a source the console staged (`pending/<name>.json`) is an
install room's source too, and the newer. All are reread every call. Folders are read with the spec that declares them (`mounts.join`),
and every plugin's for the nesting rule. The image a room runs is named only here: an `oci` digest, a built closure, or a checked pin.
"""

from __future__ import annotations

from pathlib import Path

from core.plugins.adapters import checked as checked_list
from core.plugins.adapters import pending, policystore
from core.plugins.domain import canonical, toolspin
from core.plugins.domain.block import install_launch
from core.plugins.domain.imagekey import image_key
from core.plugins.domain.image import ImageKind
from core.plugins.ports import StoreError
from core.rooms.domain.image import request_id
from core.rooms.domain.mounts import join
from core.workload.spec import SECRETS_DIR
from core.rooms.ports import Accepted, Checked

__all__ = ["PluginStore"]


def _digest_key(digest: str) -> str:
    return digest.removeprefix("sha256:")


class PluginStore:
    def __init__(self, policy_dir: Path | None = None, checked_dir: Path | None = None) -> None:
        self._policy_dir, self._checked_dir = policy_dir, checked_dir

    def accepted(self, plugin: str) -> Accepted | None:
        held = policystore.files(self._policy_dir).read(plugin)
        if held is None or held.spec.pins is None or held.spec.image is None or not canonical.intact(held.spec):
            return None
        spec = held.spec
        if (key := image_key(spec)) is None:
            return None
        grants = join([(f.path, f.mode.value, f.many) for f in (spec.capabilities.files if spec.capabilities else ())],
                      [(row.path, row.host_dir, row.mode.value if row.mode else "") for row in held.settings.files])
        secrets = tuple(row.path or f"{SECRETS_DIR}/{row.name}" for row in spec.secrets or ())
        return Accepted(spec.identity.digest, toolspin.tools_pin(spec.pins.tools), key, grants, secrets)

    def image_keys(self) -> frozenset[str]:
        """The image key of every plugin the store holds whole and intact (`accepted`): one proof that an image is this install's (`core.rooms.app.madeback`)."""
        return frozenset(found.image for name in policystore.files(self._policy_dir).names() if (found := self.accepted(name)) is not None)

    def folders(self) -> dict[str, tuple[str, ...]]:
        found: dict[str, tuple[str, ...]] = {}
        store = policystore.files(self._policy_dir)
        for name in store.names():
            if (held := store.read(name)) is not None and held.spec.capabilities is not None:
                declared = [(f.path, f.mode.value, f.many) for f in held.spec.capabilities.files]
                rows = [(folder.path, folder.host_dir, folder.mode.value if folder.mode else "") for folder in held.settings.files]
                found[name] = tuple(grant.host_dir for grant in join(declared, rows) if grant.ceiling and grant.host_dir)
        return found

    def checked(self, plugin: str) -> Checked | None:
        """The install room's source: the console's staged one if any (what it is listing for), else the list's entry."""
        listed = pending.read(plugin, self._policy_dir)
        if listed is None:
            try:
                listed = checked_list.load(self._checked_dir).get(plugin)
            except StoreError:
                return None
        if listed is None or len(listed.entry.block.servers) != 1:
            return None
        (server,) = listed.entry.block.servers
        launch = install_launch(server, next(item for item in listed.entry.launch if item.server == server.name))
        image, command = server.image, (launch.command, *launch.args)
        if image.kind is ImageKind.OCI:
            return Checked(listed.source_digest, command, dict(launch.env), key=_digest_key(image.digest))
        return Checked(listed.source_digest, command, dict(launch.env), request=request_id(image.ref, image.extra))
