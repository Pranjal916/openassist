"""Where Docker Desktop keeps the engine's disk, and whose home a folder must be in: both as the engine says.

The disk is a file beside the socket that the `com.docker.desktop.address` label names; a folder holding it would give
a room the vault's volume, so it is refused both ways. Desktop shares `/Volumes` and follows a startup-disk link the
broker cannot see, so a folder must be strictly inside the home before `HOME_SUFFIX` in the socket path. With no
label, a non-matching suffix (Desktop for Linux, Windows) or a home not `Users/<owner>`, no folder is given.
"""

from __future__ import annotations

import posixpath
from collections.abc import Mapping
from typing import Any

from core.rooms.domain.mounts import Places
from core.workload.spec import Refused

__all__ = ["places"]

SYSTEM = "Docker Desktop"
ADDRESS_LABEL = "com.docker.desktop.address"
SCHEME = "unix://"
#: What Desktop for Mac writes after the owner's home in its socket's path: `<home>/Library/Containers/com.docker.docker/Data/<socket>`.
HOME_SUFFIX = ("Library", "Containers", "com.docker.docker", "Data")
#: The folder a home sits in (`/Users/me`, `/Volumes/External/Users/me`); anything else names no home.
HOMES = "Users"
#: OrbStack: no home named, but its share ignores file owners like Desktop's (seen in `OperatingSystem`).
ORBSTACK = "orbstack"


def _unusable(address: str | None) -> Refused:
    return Refused("mount_engine_unknown", f"{SYSTEM} keeps the engine's disk in a folder of this machine, and the engine did not say "
                                           f"which in a form the broker knows ({ADDRESS_LABEL} is {address!r}): the broker cannot tell "
                                           "whether a folder holds it, so no folder is given to a room until it can")


def places(info: Mapping[str, Any], *kept: str) -> Places:
    """`kept` plus, on Desktop, the socket's folders and their homes; `Refused` (`mount_engine_unknown`) where unusable."""
    addresses = [label.partition("=")[2] for label in map(str, info.get("Labels") or ()) if label.startswith(ADDRESS_LABEL + "=")]
    if not addresses and info.get("OperatingSystem") != SYSTEM:
        orbstack = ORBSTACK in f"{info.get('OperatingSystem') or ''} {info.get('KernelVersion') or ''}".casefold()
        return Places(kept, shared=orbstack)
    folders: list[str] = []
    homes: list[str] = []
    for address in addresses or [""]:
        path = address[len(SCHEME):] if address.startswith(SCHEME) else ""
        parts = [part for part in path.split("/") if part]
        after = len(HOME_SUFFIX) + 1
        home = parts[:-after]
        if (not posixpath.isabs(path) or posixpath.normpath(path) != path or tuple(parts[-after:-1]) != HOME_SUFFIX
                or len(home) < 2 or home[-2] != HOMES):
            raise _unusable(address)
        folders.append(posixpath.dirname(path))
        homes.append("/" + "/".join(home))
    return Places((*kept, *folders), tuple(dict.fromkeys(homes)), shared=True)
