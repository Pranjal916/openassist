"""What the broker keeps so that a room's egress can be tied to a call: each call's window, on the ticket's trace and span.

The window is written when the call starts and completed when it returns (`SqliteEgress.called`, `returned`), so a broker that dies mid-call
leaves it. Which connections belong to a call is a query over the windows (`adapters/egressdb.py`), never a decision made here.

When a call returns, the room's proxy log is asked whether it still begins as smokescreen's does (`Engine.log_begins`). A proxy's log is rotated by deleting its oldest
part, and what a follower had not yet read of it is lost with no line to say so, so a call's rows must not read as whole through `/v1/egress` after that: the room
is a `gap:log_rotated` from then on. One read of the first chunk of the log a call, whatever its size. A call's return vouches only up to that moment: lines of a
call that the follower had not yet read can be rotated away while the room floods between calls, and then the gap is written at the next call's return or at the
stop, and the first call's rows read as whole until it is.
"""

from __future__ import annotations

import contextlib
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING

from core.rooms.domain.crossing import Crossings

if TYPE_CHECKING:
    from core.rooms.adapters.egressdb import SqliteEgress

__all__ = ["CROSSINGS_MAX", "Witness"]

#: The most rows one read of a trace, or of a window, gives.
CROSSINGS_MAX = 500


class Witness:
    """With no log, nothing is kept and a read finds nothing: a broker built without one witnesses no call."""

    def __init__(self, log: SqliteEgress | None, clock: Callable[[], float], intact: Callable[[str], bool] | None = None) -> None:
        self._log, self._clock, self._intact = log, clock, intact

    @contextlib.contextmanager
    def call(self, room: str, trace: str, span: str, tool: str) -> Iterator[None]:
        if self._log is None:
            yield
            return
        window = self._log.called(room, trace, span, tool, int(self._clock() * 1000))
        try:
            yield
        finally:
            self._log.returned(window, int(self._clock() * 1000))
            if self._intact is not None and not self._intact(room):
                self._log.gap(room, int(self._clock() * 1000), "log_rotated")

    def lost(self, room: str, stop: Callable[[str], object]) -> None:
        """The engine lost a live room's proxy log, from a thread of its own: the room is stopped as any stop is (its session dropped, its row closed), by
        the broker's `stop` under the lock every stop takes, so a loss and a stop that meet are two stops, and the second finds the room gone. A stop the engine
        refuses is not hidden: it reaches the follower, which says on stderr that a room ran unwitnessed and was not stopped."""
        with contextlib.suppress(LookupError):
            stop(room)

    def crossings(self, trace: str) -> Crossings:
        return Crossings() if self._log is None else self._log.crossings(trace, CROSSINGS_MAX)

    def window(self, since_ms: int) -> Crossings:
        return Crossings() if self._log is None else self._log.window(since_ms, CROSSINGS_MAX)
