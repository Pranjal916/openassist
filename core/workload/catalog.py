"""The checked catalog's one reader: `config/plugins/checked/`, one file per entry, read in sorted order.

Each `<name>.json` is one plugin entry, the object `core.plugins.domain.block.parse_entry` reads, and its `name` is the file's stem. A file
whose name starts with `_` is a list of the catalog's own, from a closed set: `_spaces.json` holds the checked spaces
(`core.spaces.adapters.checked`). `README.md` is the catalog's rules and is not read, and `.DS_Store`, the one stray macOS leaves in a folder it
opened, is passed over: it is no entry and could not be mistaken for one (`STRAYS`).

THIS READER IS THE GATE, not a repository test: the image (`COPY config/`) and the wheel (`force-include "config"`) carry the directory as
it is on the build machine's disk, untracked files included. So anything else in it refuses the whole catalog, loudly, and is never
skipped: a dotfile other than `.DS_Store`, a symlink or a path that resolves outside the directory, anything that is not a regular file, a name that is not
`<name>.json` or a listed `_` file, and an entry whose `name` is not its file's stem. Otherwise a stray file would add a vouched entry.

An entry's digest is of the entry as written, so the file it sits in is no part of it.

**A PACK IS READ OFF THE ENTRY, NOT WRITTEN IN IT** (`pack`). An entry whose server reaches a host of the owner's own network (`lan`) works only where
that service runs, so it is the opt-in homelab pack: a default install does not offer it, and the owner's lab file opts a plugin in by naming it
(`offered`). It stays installable by name. No field is added to the entry, so its closed parser, its schema and every digest are as they were.

A directory that is missing, a file that does not parse or any of the above raises (`OSError`, `ValueError`); the callers turn either into
their own `StoreError`, never an empty list. A refusal names the file and never its contents.
"""

from __future__ import annotations

import json
from collections.abc import Collection
from pathlib import Path
from typing import Any

from core import datadir
from core.workload import lan

__all__ = ["DOCS", "HOMELAB", "LISTS", "SPACES", "STRAYS", "directory", "offered", "pack", "packed", "read"]

#: The file of the catalog's checked spaces, a JSON list.
SPACES = "_spaces.json"
#: Every `_` file the catalog has; any other `_` name is refused.
LISTS = frozenset({SPACES})
#: The files beside the entries that are for people and are not read.
DOCS = frozenset({"README.md"})
#: Files an operating system leaves in a folder it opened, passed over and never read. Only these: any other dotfile still refuses the catalog.
STRAYS = frozenset({".DS_Store"})
#: The one optional pack (`lan.pack`): plugins that reach services on the owner's own network.
HOMELAB = lan.HOMELAB
pack = lan.pack


def directory() -> Path:
    return datadir.shipped_root() / "config" / "plugins" / "checked"


def _refused(file: Path, root: Path) -> str | None:
    """Why `file` may not sit in the catalog, or None for an entry, a listed `_` file or a doc."""
    name = file.name
    if name.startswith(".") and name not in STRAYS:
        return "is a hidden file"
    if file.is_symlink():
        return "is a symlink"
    if file.resolve().parent != root:
        return "resolves outside the catalog"
    if not file.is_file():
        return "is not a regular file"
    if name in DOCS or name in STRAYS:
        return None
    if file.suffix != ".json" or not file.stem:
        return "is not a <name>.json entry"
    if name.startswith("_") and name not in LISTS:
        return f"is an unknown list (the catalog has {', '.join(sorted(LISTS))})"
    return None


def read(where: Path | None = None) -> dict[str, list[Any]]:
    """`{"plugins": [entry, ...], "spaces": [space, ...]}`, each in the sorted order of its file names."""
    plugins: list[Any] = []
    spaces: list[Any] = []
    where = where or directory()
    if where.is_symlink() or not where.is_dir():
        raise FileNotFoundError(f"no checked catalog directory at {where.name}")
    root = where.resolve()
    for file in sorted(where.iterdir()):
        if why := _refused(file, root):
            raise ValueError(f"checked list: {file.name} {why}")
        if file.name in DOCS or file.name in STRAYS:
            continue
        body = json.loads(file.read_text(encoding="utf-8"))
        if file.name == SPACES:
            if not isinstance(body, list):
                raise ValueError(f"checked list: spaces is a list ({SPACES})")
            spaces = body
        elif not isinstance(body, dict) or body.get("name") != file.stem:
            raise ValueError(f"checked list: {file.name} must hold one entry whose name is {file.stem}")
        else:
            plugins.append(body)
    return {"plugins": plugins, "spaces": spaces}


def packed(where: Path | None = None) -> dict[str, str]:
    """Each entry that is in a pack, by name, and its pack. Raises as `read` does."""
    return {str(entry["name"]): found for entry in read(where)["plugins"] if (found := pack(entry))}


def offered(entry: object, opted: Collection[str]) -> bool:
    """Whether the catalog offers `entry`: one anyone can run always, one of a pack only when `opted` (the plugins the owner's lab file names) names it."""
    return pack(entry) is None or (isinstance(entry, dict) and entry.get("name") in opted)
