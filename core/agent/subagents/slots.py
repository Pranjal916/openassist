"""The room-wide gate on how many subagents run at once, and the guard grants a spawn earns.

Split out of `core/agent/subagents/tasks.py` past its 600-line ceiling
(the module-size limit). Self-contained beside `core.agent.subagents._shared`
for `SLICE_S` and the slot lever (`effective_slots`) — nothing here needs any of this package's
other split siblings.
"""

from __future__ import annotations

import sqlite3
import threading
from typing import Callable

from core.runs import cancel as cancel_mod
from core.runs.subagent_rows import schema_ready
from core.agent.subagents import escalate as escalate_mod
from core.agent.subagents._shared import SLICE_S
from core.types import now_ms
import logging
from core.security import gateway_client
from core.security import turn as turn_mod

__all__ = ["SubagentSlots", "SLOTS", "effective_slots", "begin", "workdir_name", "lineage_of",
           "release_grants_of"]


def effective_slots(conn: sqlite3.Connection | None = None) -> int:
    """How many subagents may run at once: the owner's `subagents.slots` setting, never more
    than the policy ceiling `max_subagent_slots`. The setting's own row says when it is the
    ceiling that is in force (`core.settings.store.slots_clamp_reason`). A policy without the
    ceiling raises `rails.PolicyKeyError` naming it; there is no number to fall back to."""
    from core.settings import store as settings_mod
    return max(1, min(int(settings_mod.get(conn, settings_mod.SLOTS_KEY)),
                      settings_mod.slots_ceiling()))


class SubagentSlots:
    """A room-wide gate on how many subagents run at once. Thread-safe.

    `narrow()` drops the width to one and `widen()` gives that back: a subagent waiting out a
    rate limit means the lane is short of quota, and a second one would only wait beside it.
    THE NARROWING IS COUNTED, one per leg that waited (`LegWaits`), and the full width returns
    only when every one of them has been given back — one leg ending cleanly says nothing
    about the quota another is still waiting out. Narrowing never evicts a holder; it stops
    the next one starting.
    """

    def __init__(self, width: int, *, follows_lever: bool = False):
        self._full = max(1, int(width))
        #: True only for the room's own gate, whose width is the lever's. A gate made with
        #: an explicit width (a test's, a caller's) keeps it.
        self.follows_lever = follows_lever
        self._narrowed = 0
        self._held = 0
        self._cond = threading.Condition()

    def resize(self, width: int) -> None:
        """Follow the lever: a new full width, taking effect for the next holder. Never evicts
        one, and a narrowing in force still wins until it is given back."""
        with self._cond:
            self._full = max(1, int(width))
            self._cond.notify_all()

    @property
    def _width(self) -> int:
        return 1 if self._narrowed else self._full

    @property
    def width(self) -> int:
        with self._cond:
            return self._width

    @property
    def held(self) -> int:
        with self._cond:
            return self._held

    def acquire(self, should_stop: Callable[[], bool] | None = None, *,
                slice_s: float = SLICE_S) -> bool:
        """Take a slot, waiting in slices. False — holding nothing — once `should_stop` says so.

        `should_stop` is read before every wait and after it, never under the lock: it is a
        database read, and a lock held across one would serialise every waiter behind it.
        """
        while True:
            if should_stop is not None and should_stop():
                return False
            with self._cond:
                if self._held < self._width:
                    self._held += 1
                    return True
                self._cond.wait(timeout=slice_s)

    def release(self) -> None:
        with self._cond:
            self._held = max(0, self._held - 1)
            self._cond.notify_all()

    def narrow(self) -> None:
        """Take one narrowing; the width is one until every narrowing is given back."""
        with self._cond:
            self._narrowed += 1

    def widen(self) -> None:
        """Give one narrowing back. Never below none: an extra call changes nothing."""
        with self._cond:
            self._narrowed = max(0, self._narrowed - 1)
            self._cond.notify_all()


#: The room's one gate. A module global because a room is one process.
SLOTS = SubagentSlots(effective_slots(), follows_lever=True)


def _follow_the_lever(conn: sqlite3.Connection) -> None:
    """Bring the room's gate to the width the lever and the ceiling say now. Read where a
    subagent is about to take a slot, so a change to either applies to the next one."""
    if SLOTS.follows_lever:
        SLOTS.resize(effective_slots(conn))


def _still_queued(conn: sqlite3.Connection, trace_id: str) -> bool:
    row = conn.execute("SELECT status FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    return row is not None and row["status"] == "queued"


def begin(conn: sqlite3.Connection, trace_id: str, *,
          slots: SubagentSlots | None = None) -> SubagentSlots | None:
    """Commit a queued subagent to running, or settle it stopped.

    Returns THE GATE A SLOT IS HELD ON, or None for a refusal. The caller releases that exact
    object rather than reaching for the module global: `slots or SLOTS` is resolved once, here,
    and a release anywhere else that assumed the global is the gate would leak the slot this
    call actually took (if `slots` were ever a different object) while over-releasing the
    global instead — the whole point of handing the gate back rather than a bare bool.

    THE ORDER IS THE POINT. `start_run`'s UPSERT writes `running` over whatever the row says,
    so a stop that is not caught before it is resurrected by it. So: the stop is read first;
    the slot is waited for with the stop read every slice; and the commit is one CAS — writing
    `began_ms`, requiring `queued` with no stop — so a stop between the slot and the commit
    fails it. Every refusal settles the row through `cancel.settle_unstarted`, the same CAS the
    stop walk uses, so whichever of the two gets there first closes it and the other no-ops.
    """
    if slots is None:
        _follow_the_lever(conn)
    gate = slots or SLOTS
    if cancel_mod.requested(conn, trace_id):
        cancel_mod.settle_unstarted(conn, trace_id)
        return None
    if not gate.acquire(lambda: cancel_mod.requested(conn, trace_id)
                        or not _still_queued(conn, trace_id)):
        cancel_mod.settle_unstarted(conn, trace_id)
        return None
    with conn:
        won = conn.execute(
            "UPDATE runs SET began_ms = ? WHERE trace_id = ? AND status = 'queued' "
            "AND cancel_requested_ms IS NULL AND began_ms IS NULL",
            (now_ms(), trace_id)).rowcount
    if not won:
        gate.release()
        cancel_mod.settle_unstarted(conn, trace_id)
        return None
    return gate


def workdir_name(trace_id: str) -> str:
    """The subagent's own directory under the workspace: `runs/<short id>`. A cwd, not a wall —
    every run in the room is one uid on one tmpfs, so a path the parent names is readable. The short id is the turn's own
    (`turn.short_id`): a task occurrence's trace opens with the same `task-leg:` every time, and its first eight characters would name one folder for all of them."""
    return f"runs/{turn_mod.short_id(trace_id)}"


def lineage_of(conn: sqlite3.Connection | None, trace_id: str) -> dict:
    """What a background task's every call tells the guard about whose task it is:
    `{parent_trace_id, parent_span_id, depth}`, keyword for keyword as `gateway_client` takes
    them. Empty for any other run, and on a database without migration 092.

    THE GUARD FINDS THE WEB GRANT BY THESE. "Allow web for this task" is written under
    `sub:<parent trace>:<spawn span>` (`gateway/internal/policy/subagents.go`), and a call
    that leaves them off is asked about search by search. They are also how the guard refuses
    a task's spawn, and how its audit ledger ties a task to the turn that started it.

    Empty, not partial, for a run with no parent: a foreground call must be the bytes it
    always was, and a call that names a parent is one the guard answers differently.
    """
    if conn is None or not trace_id or not schema_ready(conn):
        return {}
    row = conn.execute("SELECT parent_trace_id, parent_span_id, depth FROM runs "
                       "WHERE trace_id = ?", (trace_id,)).fetchone()
    if row is None or not row["parent_trace_id"]:
        return {}
    return {"parent_trace_id": row["parent_trace_id"],
            "parent_span_id": row["parent_span_id"] or "",
            "depth": int(row["depth"] or 0)}


def _web_grant_key(parent_trace_id: str | None, parent_span_id: str | None) -> str:
    """The run key the task's web grant lives under, spelled as the guard spells it
    (`subagentKey`): empty when either half is, or when the trace holds the separator — the
    guard writes no grant under such a key, and `sub:<parent>:` would be a prefix of every
    other task's."""
    if not parent_trace_id or not parent_span_id or ":" in parent_trace_id:
        return ""
    return f"sub:{parent_trace_id}:{parent_span_id}"


#: A task row in any of these still has a leg to run, or a card to be decided.
_NOT_OVER = (*cancel_mod.UNSETTLED, *cancel_mod.PARKED)


def _web_still_wanted(conn: sqlite3.Connection, trace_id: str, parent_trace_id: str,
                      parent_span_id: str, *, retry_decided: bool = False) -> bool:
    """Is the web the owner allowed on this spawn still owed to a task under it?

    One spawn starts one task, and "until the task ends" is that task's end — except for a
    stuck light task re-run on the chat chain, which is the same task asked again. So the key
    is kept while another row under the same spawn is not over, and for a leg about to be
    re-run (`subagentescalate.should_escalate`), whose re-run may not have its row yet. A
    question that cannot be answered releases: the re-run then asks search by search, which
    is the owner being asked, never a grant outliving what they allowed.

    `retry_decided` is the delivery's word that the re-run was asked for and did not start
    (its compare-and-swap refused it — the turn at its limit, stopped, its chat deleted), so
    `should_escalate`'s prediction no longer counts: only a sibling still open keeps the key.
    """
    try:
        open_sibling = conn.execute(
            "SELECT 1 FROM runs WHERE parent_trace_id = ? AND parent_span_id = ? "
            f"AND trace_id != ? AND status IN ({','.join('?' * len(_NOT_OVER))}) LIMIT 1",
            (parent_trace_id, parent_span_id, trace_id, *_NOT_OVER)).fetchone()
        if open_sibling is not None:
            return True
        if retry_decided:
            return False
        return bool(escalate_mod.should_escalate(conn, trace_id)[0])
    except Exception:                                                     # noqa: BLE001
        return False


def release_grants_of(conn: sqlite3.Connection, trace_id: str, *,
                      retry_decided: bool = False) -> list[str]:
    """Tell the guard a background task is over, so what the owner allowed it ends with it:
    its web grant (`sub:<parent trace>:<spawn span>`) and its own "Allow for this task" taps
    (its trace). Returns the keys named — none for a run that is not a task or not over.

    ONLY A TASK THAT IS OVER. A leg still going has not ended, and a PARKED one keeps every
    grant: it comes back when its card is decided, maybe after lunch, and the web the owner
    allowed must still be there. Called where a task's leg ends (`deliver_leg`) and where a
    parked task is closed without one (`approvals.close_paused_run`: a deny, an expiry, a
    stop); a second call for the same task costs a round trip and forgets nothing more.
    `retry_decided` as for `_web_still_wanted`: the second call a stuck leg's delivery makes
    once its retry was refused (`_release_if_not_retried`).

    NEVER RAISES. The guard can only take away on this route and its `TaskGrantTTL` is the
    backstop, so a release that did not happen costs a grant that lives until then — said in
    the log with why, and never a reason to hold back the report.
    """

    log = logging.getLogger(__name__)
    try:
        if not trace_id or not schema_ready(conn):
            return []
        row = conn.execute("SELECT parent_trace_id, parent_span_id, status FROM runs "
                           "WHERE trace_id = ?", (trace_id,)).fetchone()
        if row is None or not row["parent_trace_id"] or row["status"] in _NOT_OVER:
            return []
        keys = [trace_id]
        web = _web_grant_key(row["parent_trace_id"], row["parent_span_id"])
        if web and not _web_still_wanted(conn, trace_id, row["parent_trace_id"],
                                         row["parent_span_id"], retry_decided=retry_decided):
            keys.insert(0, web)
    except sqlite3.Error as exc:
        log.warning("background task %s: its grants were not released, because its row "
                    "could not be read (%s); the sentinel's backstop ends them", trace_id, exc)
        return []

    try:
        _released, why_not = gateway_client.release_grants(keys)
    except Exception as exc:                                              # noqa: BLE001
        why_not = f"{type(exc).__name__}: {exc}"
    if why_not:
        log.warning("background task %s: the sentinel did not release %s (%s); its backstop "
                    "ends them", trace_id, ", ".join(keys), why_not)
    return keys
