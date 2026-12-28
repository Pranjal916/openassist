"""The sweep: what a broker does on a timer to the rooms it holds.

Stops rooms past their age, closes rows the engine lost, removes unnamed containers, forgets expired rows; under
the one stop lock. An engine that cannot answer leaves a room for the next sweep.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable
from typing import TYPE_CHECKING

from core.rooms.domain.record import RoomRecord
from core.rooms.ports import Engine, EngineError, NoSuchRoomError
from core.workload import spec as workload_spec

if TYPE_CHECKING:
    from core.rooms.adapters.journal import SqliteJournal

__all__ = ["IDLE_ROOM_S", "RETENTION_DAYS", "ROOM_MAX_AGE_S", "START_GRACE_S", "TOKEN_ROOM_MAX_AGE_S", "sweep"]

#: A room older than this is stopped; tasks stop their own rooms, this bounds one that did not.
ROOM_MAX_AGE_S = 3600.0
#: A room that holds a secret is stopped at fifty minutes: a Google access token lives an hour, and a room is never to outlive its token.
TOKEN_ROOM_MAX_AGE_S = 3000.0
#: A room asked nothing this long is stopped (it holds a bridge slot).
IDLE_ROOM_S = workload_spec.IDLE_S
#: How long an audit row outlives the room's stop.
RETENTION_DAYS = 90
#: A row younger than this is never closed as lost: it covers the engine client's 30 s and the bridge's open deadline.
START_GRACE_S = 150.0


def sweep(engine: Engine, journal: SqliteJournal, now: float, *, last_call: Callable[[str], float | None], stop: Callable[[str], object],
          close_if_lost: Callable[[str, float], None]) -> list[str]:
    """The rooms stopped for age. `last_call` is our session's last call (None with no session); `close_if_lost`
    never closes a row younger than `START_GRACE_S`."""
    old: list[str] = []
    # The engine is listed before rows are read, so anything unnamed is an orphan, never a room being started.
    held = _held(engine)
    records = journal.live()
    for record in records:
        try:
            if _over(record, now, last_call(record.room)):
                stop(record.room)
                old.append(record.room)
            elif now - record.started > START_GRACE_S:
                close_if_lost(record.room, now)
        except (NoSuchRoomError, EngineError):          # a stop that met another stop, or an engine that would not; anything else is a bug and ends the sweep
            continue
    for room in sorted(held - {record.room for record in records}):
        with contextlib.suppress(EngineError):
            engine.remove(room)
    journal.prune(now - RETENTION_DAYS * 86400)
    return old


def _over(record: RoomRecord, now: float, last_call: float | None) -> bool:
    """Past its age (fifty minutes with a secret), idle, or with no session here (after a restart nothing can call it)."""
    if now - record.started > (TOKEN_ROOM_MAX_AGE_S if record.secrets else ROOM_MAX_AGE_S):
        return True
    if not record.plugin:
        return False                                       # the broker's own one-shot ends itself, inside its own timeout
    return now - record.started > START_GRACE_S if last_call is None else now - last_call > IDLE_ROOM_S


def _held(engine: Engine) -> set[str]:
    try:
        return engine.held()
    except EngineError:
        return set()
