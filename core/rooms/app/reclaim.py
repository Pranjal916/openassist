"""What the last run left: at boot, every room the engine marks as this broker's is removed and every row it left open is closed.

A session is the connection that died with that run, so nothing can call into those rooms again, and they still hold the tokens that run
minted (`docker compose down` leaves `oa-room-*` running). The check is `Engine.held`, which names only what the engine marks as a room of
THIS broker: a room of another broker on the same engine, or a container that is no room, is never touched. An engine that does not answer
leaves them to the sweep; one that will not remove a room leaves that room and its row to it.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

from collections.abc import Callable

from core.rooms.ports import Engine, EngineError

if TYPE_CHECKING:
    from core.rooms.adapters.journal import SqliteJournal

__all__ = ["reclaim"]


def reclaim(engine: Engine, journal: SqliteJournal, stop: Callable[[str], object], say: Callable[[str], None]) -> list[str]:
    """The rooms removed, each said as it goes. `stop` is the broker's own stop (the row closed under its lock); it runs only at boot, before
    a start can be in flight."""
    try:
        held = engine.held()
    except EngineError as exc:
        say(f"could not list the rooms the last run left: {exc}")
        return []
    removed: list[str] = []
    for room in sorted(held | {row.room for row in journal.live()}):
        record = journal.get(room)
        try:
            if record is not None and record.stopped is None:
                stop(room)
            else:
                engine.remove(room)
        except EngineError as exc:
            say(f"room {room} was left by the last run and was not removed: {exc}")
            continue
        if room in held:
            say(f"removed room {room}{f' of {record.plugin}' if record and record.plugin else ''}, left by the last run")
            removed.append(room)
    return removed
