"""A Stop is heard while a call is in flight.

The loop is one synchronous thread, so the watcher reads the stop request (`core.runs.cancel`) on its own
connection and calls the run's cutters: kill the command's process group, stop the plugins' rooms, shut the
model call's connections. The blocked call errors and the loop's boundary check ends the run as stopped. It
keeps cutting every poll while the stop stands; cutters are repeatable, and one that raises is logged and
does not stop the others.
"""

from __future__ import annotations

import contextlib
import logging
import sqlite3
import threading
from collections.abc import Callable, Iterator
from contextlib import closing

from core.db import migrate as migrations
from core.runs import cancel as cancel_mod

__all__ = ["Stopwatch", "POLL_S"]

log = logging.getLogger(__name__)

#: How often the stop request is read. A stop is heard within this, and the cut is then what a call takes to notice its process is gone.
POLL_S = 0.25


class Stopwatch:
    """`with Stopwatch(conn, trace_id, cutters): ...` for a run's span. `conn` only names the file; the
    watcher opens its own connection (sqlite connections are per thread). An in-memory database gets no
    watcher (`thread` is None)."""

    def __init__(self, conn: sqlite3.Connection | None, trace_id: str, cutters: list[Callable[[], object]], *,
                 poll_s: float = POLL_S, on_shielded: Callable[[str], None] | None = None) -> None:
        self.trace_id, self.cutters, self.poll_s = trace_id, cutters, poll_s
        #: Told once, by the call's own name, when a stop lands on a call that is being let finish (`shielded`): the screen says what the run is waiting for.
        self._on_shielded, self._told = on_shielded, False
        self._holding: list[str] = []
        self._path = _file_of(conn)
        self._done = threading.Event()
        self.thread: threading.Thread | None = None
        self._shield = 0
        self._guard = threading.Lock()
        #: The most each cutter took at once, by name: a killed process group stays counted until its wait returns, so a count is the largest seen and not a sum of polls.
        self._took: dict[str, int] = {}
        #: The calls executing now that a stop would cut (a plugin call, a command), by the name the loop gave them, and those a stop did cut, once each.
        self._flying: list[str] = []
        self._cut_in_flight: list[str] = []

    def __enter__(self) -> "Stopwatch":
        if self._path:
            self.thread = threading.Thread(target=self._watch, daemon=True, name=f"stopwatch:{self.trace_id[:8]}")
            self.thread.start()
        return self

    def __exit__(self, *_exc) -> None:
        self._done.set()
        if self.thread is not None:
            self.thread.join(timeout=2.0)

    def _watch(self) -> None:
        try:
            with closing(migrations.connect(self._path)) as conn:
                while not self._done.wait(self.poll_s):
                    if cancel_mod.requested(conn, self.trace_id):
                        self._cut()
        except Exception as exc:                                      # noqa: BLE001
            # a watcher that cannot read the row leaves the run with the boundary checks it always had
            log.warning("the stop watcher for %s ended: %s: %s", self.trace_id, type(exc).__name__, exc)

    @property
    def cut(self) -> list[dict]:
        """What the stop cut, for the run's closing words: each cutter that took something with the most it took (`{"cut": name, "count": n}`), then each call it cut
        while it was executing (`{"cut": "in_flight", "tool": name}`): whether such a call finished is not known."""
        return [*({"cut": name, "count": count} for name, count in self._took.items() if count > 0),
                *({"cut": "in_flight", "tool": name} for name in self._cut_in_flight)]

    @contextlib.contextmanager
    def flying(self, name: str) -> Iterator[None]:
        """A call a stop would cut mid-flight: a plugin's call, a command. If one lands while it runs, the call is named in `cut` as cut in flight, with its outcome unknown."""
        with self._guard:
            self._flying.append(name)
        try:
            yield
        finally:
            with self._guard:
                self._flying.remove(name)

    @contextlib.contextmanager
    def shielded(self, name: str = "") -> Iterator[None]:
        """A call that must not be cut mid-flight: an irreversible one executing under a ticket. While it runs
        a stop cuts nothing; the loop's boundary ends the run after, and anything still owed is cut when it
        returns. The loop says what was let finish."""
        with self._guard:
            self._shield += 1
            self._holding.append(name)
        try:
            yield
        finally:
            with self._guard:
                self._shield -= 1
                self._holding.remove(name)

    def _cut(self) -> None:
        with self._guard:
            if self._shield:
                held = self._holding[0] if self._holding else ""
                tell = self._on_shielded is not None and not self._told
                self._told = self._told or tell
            else:
                held, tell = "", False
        if tell:
            try:
                self._on_shielded(held)
            except Exception as exc:                                  # noqa: BLE001
                log.warning("saying %s was let finish failed: %s: %s", self.trace_id, type(exc).__name__, exc)
        with self._guard:
            if self._shield:
                return
        with self._guard:
            for name in self._flying:
                if name not in self._cut_in_flight:
                    self._cut_in_flight.append(name)
        for cutter in self.cutters:
            try:
                taken = cutter()
            except Exception as exc:                                  # noqa: BLE001
                log.warning("cutting %s for a stop failed: %s: %s", self.trace_id, type(exc).__name__, exc)
                continue
            if isinstance(taken, int) and not isinstance(taken, bool) and taken > 0:
                name = getattr(cutter, "__name__", "call")
                self._took[name] = max(self._took.get(name, 0), taken)


def _file_of(conn: sqlite3.Connection | None) -> str:
    """The file `conn` is open on, or "" for none (in memory, a temporary database, or no connection)."""
    if conn is None:
        return ""
    try:
        row = conn.execute("SELECT file FROM pragma_database_list WHERE name = 'main'").fetchone()
    except sqlite3.Error:
        return ""
    return str(row[0] or "") if row is not None else ""
