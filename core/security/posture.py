"""The sentinel's per-run posture, recorded durably on the run.

Each `/authorize` and `/execute` answer carries `posture: {memory, internet}`: the session's posture
joined with the run's reads, so a run row's flags say what the memory rule ran under. What the run
itself read comes from its `tool_call` rows (`core.views.reads.trace.read_outside`).

Monotonic: a flag is only raised (`flag | new`), so a missing or late answer cannot lower it, and a
child's raised flag is raised on its parent's row too. `Posture` is the session's word (what it read
since the owner last tapped Start clean), given at turn start and per call; `core.memory.door` takes it.
The run row's flags are visible, not enforced.
"""

from __future__ import annotations

import contextlib
import contextvars
import logging
import sqlite3
from dataclasses import dataclass

__all__ = ["Posture", "parse", "joined", "session_key", "use", "at_turn_start", "record", "raise_flags",
           "memory_and_web"]

log = logging.getLogger(__name__)

BOTH = "both read"


@dataclass(frozen=True)
class Posture:
    """What the sentinel says the session has read: the memory folder, and the internet.

    `derived` is on the answer to a MEMORY WRITE alone: the sentinel found in its words what it would have asked about under `outside_spans.memory_write: ask`, and the owner chose `label`
    (`gateway/internal/policy/outside_spans.go`, `DerivedWrite`). The door stamps that claim `tainted-derived` whatever the run read. It is never a verdict about the session: nothing
    stores it, and it adds doubt only, so a missing one (an older sentinel, a room that does not state it) is the label the claim's lineage gives."""

    memory: bool = False
    internet: bool = False
    derived: bool = False


def parse(raw: object) -> Posture | None:
    """The `posture` object of a sentinel answer.

    FAILS CLOSED: a flag is clean only when it is a literal `false`, so a flag that is missing, `1`
    or `"true"` reads as set. None is an answer that carried no posture: UNKNOWN, and it must be
    read as tainted, never as clean (the memory rule inherits this; a `None` access row is
    "unknown", not "clean")."""
    if not isinstance(raw, dict):
        return None
    return Posture(memory=raw.get("memory") is not False,
                   internet=raw.get("internet") is not False,
                   derived=raw.get("derived") is True)


def joined(*seen: Posture | None) -> Posture:
    """The posture that holds everything each of `seen` says: a flag set in any of them is set, and one that none can lower. A `None` among them is an
    answer nobody could read (a room that stated nothing, a sentinel that could not be asked) and counts as both flags, never as clean."""
    if any(one is None for one in seen):
        return Posture(memory=True, internet=True)
    return Posture(memory=any(one.memory for one in seen if one), internet=any(one.internet for one in seen if one),
                   derived=any(one.derived for one in seen if one))


def session_key(session_id: str) -> str:
    """The key the sentinel keeps a session's posture under (`policy.SessionKey`): what Start clean
    releases at `/grants/release`."""
    return f"session:{session_id}"


_turn_start: contextvars.ContextVar[Posture | None] = contextvars.ContextVar(
    "openassist_turn_start_posture", default=None)


def at_turn_start() -> Posture | None:
    """The posture the sentinel gave this turn at `/turns/begin`, or None outside a turn."""
    return _turn_start.get()


@contextlib.contextmanager
def use(posture: Posture | None):
    """Make `posture` the turn's start posture for this block. None leaves what was ambient."""
    if posture is None:
        yield
        return
    token = _turn_start.set(posture)
    try:
        yield
    finally:
        _turn_start.reset(token)

_RAISE = ("UPDATE runs SET posture_memory = posture_memory | ?, "
          "posture_internet = posture_internet | ? WHERE trace_id = ?")
_PARENT = "SELECT parent_trace_id FROM runs WHERE trace_id = ?"


def record(conn: sqlite3.Connection | None, trace_id: str, decision) -> None:
    """Raise this run's flags (and its parent's) to what `decision` says the sentinel saw.

    `decision` is a gateway answer; one that carries no posture changes nothing. A failure to
    write is logged and swallowed, because the label is visible-only and a record that cannot
    be kept must not fail the call it describes."""
    raise_flags(conn, trace_id,
                memory=bool(getattr(decision, "posture_memory", False)),
                internet=bool(getattr(decision, "posture_internet", False)))


def raise_flags(conn: sqlite3.Connection | None, trace_id: str, *, memory: bool = False,
                internet: bool = False) -> None:
    """Raise this run's flags (and its parent's) to the given ones. For a reader that knows,
    from the file it is about to open, what the sentinel's own path-based rule can miss (a
    synced-mail read by an absolute or symlinked spelling). Never lowers; a failure to write
    is logged and swallowed, as in `record`."""
    memory, internet = int(bool(memory)), int(bool(internet))
    if conn is None or not trace_id or not (memory or internet):
        return
    try:
        with conn:
            conn.execute(_RAISE, (memory, internet, trace_id))
            parent = conn.execute(_PARENT, (trace_id,)).fetchone()
            if parent and parent[0]:
                conn.execute(_RAISE, (memory, internet, parent[0]))
    except sqlite3.Error:
        log.warning("could not record the run posture for %s", trace_id, exc_info=True)


def memory_and_web(memory, internet) -> str | None:
    """`"both read"` when the run's flags say its session had read the memory folder and the
    internet, else `None`. The session's posture, not the run's own reads."""
    return BOTH if memory and internet else None
