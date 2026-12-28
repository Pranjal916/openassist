"""Listing a host directory's folders for the picker: only names, only where a plugin may be given a folder.

The picker goes nowhere the mount rules refuse, except the start (home on Desktop, `/home` elsewhere) and Linux
homes below it, walked through and never given (`pickable`). Each name is judged the same way. A linked directory
is not listed (`hostlinks.py`). The look and the listing are two one-shots, so a link swapped between them is
listed by target; only the owner can do that, only names show, and a start has the same window.
"""

from __future__ import annotations

import posixpath
from collections.abc import Callable
from dataclasses import dataclass

from core.rooms.app.folders import places
from core.rooms.app.hostlinks import HostLinks
from core.rooms.domain import folders as asking
from core.rooms.domain.mounts import Grant, Places, mounts
from core.workload.spec import Refused, READ_ONLY, RoomSpec
from core.rooms.domain.record import Ran
from core.rooms.ports import Engine, EngineError

__all__ = ["Browse", "Listing", "START_ON_LINUX"]

#: Where the picker starts when the engine names no home: the one folder above the homes the broker can name without being told.
START_ON_LINUX = "/home"
LISTING_TIMEOUT_S = 10.0
#: The name `mounts.py` and the link look are asked about: their sentences open with it, and `__call__` takes it off.
WHO = "this folder"


@dataclass(frozen=True)
class Listing:
    """`path` listed, `root` the picker's floor, `folders` names; `pickable` whether `path` may be given; `home` whether
    `root` is the owner's."""

    path: str
    root: str
    folders: tuple[str, ...]
    truncated: bool
    pickable: bool
    home: bool


class Browse:
    """`run` is `Broker.run_once`, `look` the link look, `engine` the engine's word on the host and `image` the pinned busybox."""

    def __init__(self, run: Callable[[RoomSpec, float, int], Ran], look: HostLinks, engine: Engine, engine_socket: str, image: str) -> None:
        self._run, self._look, self._engine, self._socket, self._image = run, look, engine, engine_socket, image

    def __call__(self, path: str = "") -> Listing:
        """`Refused` for a folder no plugin may be given (or no look), `EngineError` for an engine failure; the rules' own sentences."""
        try:
            return self._list(path)
        except Refused as exc:
            raise Refused(exc.code, str(exc).removeprefix(f"{WHO}: ")) from None

    def _list(self, path: str) -> Listing:
        if any(ord(ch) < 0x20 or ch == "\x7f" for ch in path):
            raise Refused("mount_root", f"{path!r} is not an absolute, normalised folder other than /")
        seen, reserved = places(self._engine, self._socket)
        root = min(seen.within) if seen.within else START_ON_LINUX
        where = path or root
        if where != root:
            self._may(where, seen, reserved, listing=True)
        if not self._image:
            raise Refused("mount_unchecked", "OpenAssist could not look at the folders on this computer (the broker was given no image to look with)")
        self._look(WHO, [where], seen.within)
        ran = self._ask(where)
        if ran.exit_code != 0:
            raise Refused("mount_unreadable", asking.unreadable(where, desktop=seen.shared))
        found, cut = asking.names(ran.stdout)
        offered = tuple(n for n in found if self._fits(posixpath.join(where, n), seen, reserved, listing=True))
        return Listing(where, root, offered, cut, where != root and self._fits(where, seen, reserved), bool(seen.within))

    def _may(self, path: str, seen: Places, reserved: tuple[str, ...], listing: bool = False) -> None:
        mounts(WHO, [Grant("/browse", READ_ONLY, path)], {}, reserved, within=seen.within, listing=listing)

    def _fits(self, path: str, seen: Places, reserved: tuple[str, ...], listing: bool = False) -> bool:
        try:
            self._may(path, seen, reserved, listing)
        except Refused:
            return False
        return True

    def _ask(self, path: str) -> Ran:
        """A listing that cannot start is retried once after pulling its image, as on a fresh engine."""
        spec = asking.listing(self._image, path)
        try:
            try:
                return self._run(spec, LISTING_TIMEOUT_S, asking.MAX_OUT_BYTES)
            except EngineError:
                self._engine.pull(self._image)
                return self._run(spec, LISTING_TIMEOUT_S, asking.MAX_OUT_BYTES)
        except EngineError as exc:
            raise Refused("mount_unchecked", f"OpenAssist could not look at the folders on this computer ({exc})") from None
