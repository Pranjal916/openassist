"""The folders of a plugin's room: its accepted spec's declared files joined to the owner's settings, checked at every start against the
engine's own places, every other plugin's folders and the paths the room keeps for its secrets and its gate (`domain/mounts.py` has the
rules), then looked at on the host for a link on the way to each (`hostlinks.py`)."""

from __future__ import annotations

from collections.abc import Sequence

from core import datadir, runtime
from core.rooms.app.hostlinks import HostLinks
from core.rooms.domain.mounts import Places, mounts
from core.rooms.domain.record import RoomRecord
from core.rooms.domain.roomgate import GATE_DIR
from core.workload.spec import SECRETS_DIR, Mount, RoomSpec
from core.rooms.ports import Accepted, Engine, Plugins

__all__ = ["folders", "places"]


def _sources(mount: str) -> list[str]:
    """The folders a record's `src:dst:mode` may name: a path may hold a colon, so every `:/` is a boundary, and each is held."""
    body = mount.rpartition(":")[0]
    return [body[:at] for at in range(len(body)) if body.startswith(":/", at)]


def places(engine: Engine, engine_socket: str) -> tuple[Places, tuple[str, ...]]:
    """What the engine says of the host, and every place no folder is given at, under or above: the engine's socket, the data directory and
    what the engine keeps. The data directory is a host path only for a broker that runs on the host; in a container `/data` is a volume,
    which the engine lists."""
    data = () if runtime.in_container() else (str(datadir.data_root()),)
    seen = engine.places()
    return seen, (engine_socket, *data, *seen.reserved)


def folders(spec: RoomSpec, accepted: Accepted | None, plugins: Plugins, engine: Engine, engine_socket: str, look: HostLinks,
            live: Sequence[RoomRecord] = ()) -> tuple[Mount, ...]:
    """None for a room that has no declared file, and for an install room (`accepted` is None: it joins nothing). `live` is the plugins'
    rooms still running: a folder one holds that the settings no longer give (a room that kept running in what was taken away) is another's
    for the nesting rule, and so is a folder of this plugin's own that is not one it is given now."""
    if accepted is None or not accepted.files:
        return ()
    others = {name: roots for name, roots in plugins.folders().items() if name != spec.plugin}
    given = {grant.host_dir for grant in accepted.files}
    others |= {f"room {r.room}": tuple(src for m in r.mounts for src in _sources(m) if r.plugin != spec.plugin or src not in given)
               for r in live if r.plugin and r.stopped is None}
    seen, reserved = places(engine, engine_socket)
    held = mounts(spec.plugin, accepted.files, others, reserved, (SECRETS_DIR, GATE_DIR, *accepted.secret_paths), within=seen.within)
    look(spec.plugin, [m.src for m in held], seen.within)
    return held
