"""The gate: the few lines a room runs before its server, and what decides which shell runs them.

A room with secret files starts behind `GATE`: it waits for the broker's last upload, exports each `NAME path` as the
file's content and `exec`s the server, so no variable shows in `docker inspect`. The shell is the image's `/bin/sh`,
or the `roomgate` busybox (applets by path) when the broker found none in the image itself, never by a label. The
gate replaces the entrypoint; the server's argv follows it (`command`).
"""

from __future__ import annotations

import posixpath
from collections.abc import Callable, Mapping, Sequence
from typing import Any

from core.workload.layout import EXPORTS, READY
from core.rooms.domain.roomgate import BUSYBOX
from core.workload.spec import SECRETS_DIR

__all__ = ["BUSYBOX_GATE", "GATE", "SHELL", "command", "entrypoint", "script", "shell_in"]

SHELL = "/bin/sh"
#: Links followed from `/bin/sh` before it counts as a loop.
MAX_LINKS = 8
#: Go's `fs.ModeType`, which the engine's stat header reports a mode in: a directory, a link, a device, a pipe, a socket.
_MODE_TYPE = 0x8F280000


def script(sleep: str = "sleep", cat: str = "cat") -> str:
    """Waits for the marker (111 after thirty seconds), exports each `NAME path` as content, runs the command; an
    unreadable file exits 112, so a promised variable is never missing. Contents are read, never parsed by the shell."""
    return (f'n=0; until [ -e {SECRETS_DIR}/{READY} ]; do n=$((n+1)); [ "$n" -gt 600 ] && exit 111; {sleep} 0.05; done; '
            f'if [ -e {SECRETS_DIR}/{EXPORTS} ]; then while read -r k p; do v=$({cat} "$p") || exit 112; export "$k=$v"; done '
            f'< {SECRETS_DIR}/{EXPORTS}; fi; exec "$@"')


GATE = script()
BUSYBOX_GATE = script(f"{BUSYBOX} sleep", f"{BUSYBOX} cat")


def entrypoint(busybox: bool) -> list[str]:
    """What the room's entrypoint is made: the gate under the image's own shell, or under the busybox of the gate volume. `--` is `$0`."""
    return [BUSYBOX, "sh", "-c", BUSYBOX_GATE, "--"] if busybox else [SHELL, "-c", GATE, "--"]


def command(config: Mapping[str, Any], given: Sequence[str]) -> list[str]:
    """What the gate execs: the image's Entrypoint, then the spec's command in place of Cmd."""
    return [*(config.get("Entrypoint") or []), *(given or config.get("Cmd") or [])]


def runnable(found: Mapping[str, Any]) -> bool:
    """Whether a stat is a regular file the gate's uid may run: rooms own nothing and join no group, so only `other`'s x bit counts."""
    mode = found.get("mode")
    return isinstance(mode, int) and not mode & _MODE_TYPE and bool(mode & 0o001)


def _target(link: str, target: str) -> str:
    """The link's target as an absolute in-image path, `.`/`..` removed textually (`..` at root stays root).

    Textual and kernel resolution can differ through linked directories; either error is safe (the busybox gate,
    or a room that will not start), never a server outside the gate."""
    parts: list[str] = []
    for part in (target if target.startswith("/") else posixpath.join(posixpath.dirname(link), target)).split("/"):
        if part == "..":
            if parts:
                parts.pop()
        elif part not in ("", "."):
            parts.append(part)
    return "/" + "/".join(parts)


def shell_in(stat: Callable[[str], Mapping[str, Any] | None]) -> bool:
    """Whether `/bin/sh` is there and runnable once links are followed, from the engine's stat (`linkTarget`).

    A dangling link, a loop (`MAX_LINKS`), a directory or a non-runnable file is no shell."""
    path, seen = SHELL, set()
    for _ in range(MAX_LINKS + 1):                  # the links, and the file at the end of them
        found = stat(path)
        if found is None:
            return False
        if not (target := found.get("linkTarget")):
            return runnable(found)
        seen.add(path)
        if (path := _target(path, str(target))) in seen:
            return False
    return False
