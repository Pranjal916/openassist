"""A folder slot: the one shape of a room path that stands for several of the owner's folders.

A plugin's declared file may be a slot (`many`): its path is a directory in the room that is never itself a mount, and each folder the owner
adds stands at `<slot>/<name>`. The console derives `<name>` from the folder's basename when it saves the folder; the broker does not trust that
and reads the grammar again at every start (`core/rooms/domain/mounts.py`, `mount_slot`). The grammar and the cap live here, once, and the plugins' side
(`core.plugins.domain.slots`) imports them, so the two cannot drift.
"""

from __future__ import annotations

import re

__all__ = ["MANY_MAX", "NAME", "NAME_MAX", "clean", "folder_name"]

#: The most folders one slot takes; the console refuses the one after it and the broker refuses a settings file that holds more.
MANY_MAX = 8

#: One path component of a room: lower-case letters, digits, `.`, `_` and `-`, 1 to `NAME_MAX` characters (`.` and `..` are excluded by `clean`).
NAME_MAX = 64
NAME = rf"[a-z0-9._-]{{1,{NAME_MAX}}}"
_NAME = re.compile(NAME)


def clean(name: str) -> bool:
    """Whether `name` is one clean component of a slot."""
    return _NAME.fullmatch(name) is not None and name not in {".", ".."}


def folder_name(slot: str, path: str) -> str | None:
    """`<name>` when `path` is exactly `<slot>/<name>` with one clean component; `None` for the slot itself, anything deeper and any other path."""
    head, sep, name = path.rpartition("/")
    return name if sep and head == slot and clean(name) else None
