"""A stored plugin as the use cases read it: its three files together, whether its spec is whole, the version it was checked at, and whether the checked list still
vouches for it."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from core.plugins.domain import origin
from core.plugins.domain.settings import Settings
from core.plugins.domain.workload_spec import WorkloadSpec

if TYPE_CHECKING:
    from core.plugins.domain.block import Listed

__all__ = ["Plugin", "version_of", "vouched", "whole"]


@dataclass(frozen=True)
class Plugin:
    spec: WorkloadSpec
    #: The server's `tools/list` as it sent it.
    tools: tuple[Mapping[str, Any], ...]
    settings: Settings
    #: The hash of the settings file this was read from, which a write passes back as the state it was built from.
    rev: str


def version_of(spec: WorkloadSpec) -> str:
    """The version a plugin was checked at. The spec's own is a placeholder (`0`) for an entry checked by digest, which prints as the start
    of the digest instead, as the card did (`installcard.checked_at`). A package with no version prints the start of its tarball's sha256,
    which the owner pinned: the same value as its card, and not the image's digest."""
    if spec.identity.version != "0":
        return spec.identity.version
    pin = origin.recorded(spec.origin, spec.identity.name).pin
    if pin:
        return "sha256:" + pin[:12]
    if spec.image is None or not spec.image.digest:
        return spec.identity.version
    return "sha256:" + spec.image.digest.removeprefix("sha256:")[:12]


def whole(spec: WorkloadSpec) -> bool:
    """A spec of the plugin fields a page reads. One without them is not a plugin of the store, and the sentinel refuses it as well."""
    return all(field is not None for field in (spec.image, spec.tier, spec.capabilities, spec.pins, spec.directions))


def vouched(listed: Mapping[str, Listed], name: str, spec: WorkloadSpec) -> bool:
    """Whether the checked list still carries `name` at the digest this plugin was installed from. A plugin that came from the registry is
    never the list's, whatever its name or digest: what a spec records of its origin cannot claim the list's word, and the list's word
    cannot be claimed for a plugin that did not come from it."""
    found = listed.get(name)
    return (found is not None and spec.pins is not None and found.source_digest == spec.pins.manifest
            and origin.recorded(spec.origin, name).checked)
