"""The door writes the thread: one row per leg end of a subagent, idempotent, after any
foreground turn in the conversation has written its own answer.

Split out of `core/agent/subagents/tasks.py` past its 600-line ceiling
(the module-size limit). Needs `core.agent.subagents.retry` (the stuck-task
retry a terminal delivery tries once) and `core.agent.subagents.slots` (a task's grants, released
with its last leg) — both load cleanly before this module, since neither of them needs
anything back from here at import time.
"""

from __future__ import annotations

import contextlib
import logging
import re
import sqlite3
import threading
import time
from typing import Callable, Sequence

from core.agent.render import reader_data
from core.config import fence
from core.agent.loop.outcome import RunOutcome
from core.runs import cancel as cancel_mod
from core.security import provenance
from core.agent.subagents import escalate as escalate_mod
from core.agent.subagents import reader as reader_mod
from core.agent.subagents.retry import escalated_to, _stuck_line_beside_the_report
from core.agent.subagents.slots import release_grants_of
from core.agent.subagents._shared import (
    KIND, REPORT_CAP_TOKENS, _CHARS_PER_TOKEN, DEFER_CAP_S, _DEFER_POLL_S, _ANSWER_GRACE_MS,
    _connect,
)
from core.types import now_ms
from core.runs import inflight as inflight_mod
from core.agent.subagents import sources as sources_mod
from core.sessions import store as sessions_mod
from core import runtime

__all__ = ["foreground_busy", "report_text", "deliver_leg", "finish_here", "report_a_refusal", "on_report"]

logger = logging.getLogger(__name__)


def report_a_refusal(conn: sqlite3.Connection, trace_id: str, said: str, finish) -> None:
    """A background task refused before it ran still reports back, through its launch's own
    `finish`. A failing report is logged, never raised: the refusal's frame must still go out."""
    if finish is None:
        return
    try:
        finish(conn, RunOutcome(trace_id, "error", said))
    except Exception:                                                     # noqa: BLE001
        logger.exception("the report of refused task %s was not delivered", trace_id)


def foreground_busy(conn: sqlite3.Connection, conversation_id: str) -> bool:
    """Is a FOREGROUND turn in this conversation between its question and its answer row?

    `inflight.live_run` (parents only) answers the running half. The other half is the gap
    after a run settles and before its answer is appended — the door writes that row after
    the room writes the run's, so a report arriving in it would land between Q and A. A turn
    that is only queued is not waited for: it re-reads history when it starts.
    """

    live = inflight_mod.live_run(conn, conversation_id)
    if live is not None and live.get("state") != "paused":
        return True
    # THE ANSWER ROW, NOT ANY ROW OF THE RUN'S: a message the owner sent it (`kind='steer'`) and the answer it had given when one arrived carry its trace
    # too, and were written while it ran, so a report read either as the answer and landed between the run's end and its answer. A resumed run's
    # answer takes its pause bubble's place and keeps that bubble's older stamp (`answer_in_place`), so for it the row's status saying how the run
    # ended is the answer.
    return conn.execute(
        "SELECT 1 FROM runs r WHERE r.conversation_id = ? AND r.parent_trace_id IS NULL "
        "AND r.status NOT IN ('queued', 'running') AND r.ended_ts >= ? "
        "AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.trace_id = r.trace_id AND m.role = 'assistant' "
        "AND m.kind IS NULL AND (m.created_ms >= r.ended_ts OR (r.resumed_count > 0 AND m.status = r.status))) LIMIT 1",
        (conversation_id, now_ms() - _ANSWER_GRACE_MS)).fetchone() is not None


def _wait_out_the_foreground(conn: sqlite3.Connection, conversation_id: str,
                             cap_s: float = DEFER_CAP_S) -> None:
    deadline = time.monotonic() + cap_s
    while foreground_busy(conn, conversation_id) and time.monotonic() < deadline:
        time.sleep(_DEFER_POLL_S)


def _capped(text: str) -> str:
    limit = REPORT_CAP_TOKENS * _CHARS_PER_TOKEN
    if len(text) <= limit:
        return text
    return text[:limit].rstrip() + "\n\n(cut; full report in the trace)"


#: A line that only cites the owner's notes: a path (`memory/2030-01-15.md`, `MEMORY.md`, with a line), or the source a claim ends on (`[own] you, chat, 2030-01-15`, `you, chat, 2030-01-15`), alone or
#: listed, after an optional "Source:" and inside optional brackets, emphasis or a dash. Its model is told to cite what it reads from memory (`persona.MEMORY_RULES`), and a task that was
#: handed a note it did not use ended its report on it.
_NOTE = r"(?:memory/[\w./-]+?\.md|MEMORY\.md)(?::\d+(?:-\d+)?)?"
_SOURCE_TAG = r"(?:\[(?:own|outside|tainted-derived|imported)\]\s*)?you,\s*chat(?:\s+[0-9a-f]{8})?,\s*\d{4}-\d{2}-\d{2}"
_CITES_A_NOTE = re.compile(rf"[\s>*_\u2014\u2013-]*[(\[]?\s*(?:(?:sources?|from|see)\s*:?\s*)?(?:(?:{_NOTE}|{_SOURCE_TAG})[\s,;]*)+[)\]]?[*_.\s]*", re.IGNORECASE)


def _without_note_citations_at_the_end(body: str) -> str:
    """`body` less the lines at its very end that only cite the owner's notes; as it was when nothing but citations would be left."""
    lines = body.rstrip().split("\n")
    while len(lines) > 1 and _CITES_A_NOTE.fullmatch(lines[-1]):
        lines.pop()
    kept = "\n".join(lines).rstrip()
    return kept if kept and not _CITES_A_NOTE.fullmatch(kept) else body


#: What a stopped task's report says of its stop, under its header, for the owner and the model that started it alike: the task's own "stopped by you" was
#: read by that model as itself, and it told the owner the join or a time limit had stopped a helper the owner had stopped .
STOPPED_BY_THE_USER = ("Stopped by the user, who pressed Stop before it finished. No time limit, no join and no step of the assistant's stopped it; "
                       "\"stopped by you\" in it means the user.")
STOPPED = "Stopped before it finished, by a stop request{by}; no time limit and no join stopped it."


def stopped_line(status: str, by: str | None) -> str:
    """Who stopped a task, for its report (`report_text`): the user for a stop the owner asked for (`runs.cancel_requested_by`), "" for a task that was not
    stopped."""
    if status != cancel_mod.STATUS:
        return ""
    if by == "owner":
        return STOPPED_BY_THE_USER
    return STOPPED.format(by=f" ({' '.join(str(by).split())[:60]})" if by else "")


def report_text(title: str, status: str, output: str, trace_id: str, *,
                stuck: str | None = None, sources: Sequence[str] = (),
                reader: bool = False, session: str = "", stopped_by: str | None = None) -> str:
    """What the thread says for one leg end of a subagent. `stuck` is the line a stuck light
    task carries (`escalate_if_stuck`), between the header — which the bubble reads back — and
    the body. `sources` are the pages the task read (`subagentsources.fetched`), listed LAST,
    after the cut, so a body at `REPORT_CAP_TOKENS` never pushes them out. A reader's body
    is fenced as data (`reader_data`): it is the plugin's words, summarised. Any other body has
    the fence's tag escaped, so the thread's replay can tell a reader's report by its fence.

    **THE ROW IS THE THREAD'S, NOT THE MODEL'S.** The model is never handed it as its own words: the replay gives it as the result of a call, fenced as
    data whoever wrote the task (`core.sessions.compacthistory.report_messages`), and `join` fences it the same way. `session` is the conversation the row
    goes into, whose mark a reader's fence carries. `stopped_by` is who asked a `cancelled` task to stop (`runs.cancel_requested_by`), said under the header
    (`stopped_line`)."""

    # ONE LINE: a title the model chose that held a line break could start a line of its own, and a fence's opening is recognised at a line's start.
    name = " ".join((title or "a background task").split())
    cited = sources_mod.section(sources)
    if status == "abandoned":
        lost = f"Background task '{name}' was lost when the assistant restarted."
        return f"{lost}\n\n{cited}" if cited else lost
    # lazy: `core.agent.loop.run` imports `core.agent.loop.executors`, which reaches
    # `core.agent.subagents.tasks`, which reaches this module — a module-level edge here closes
    # that loop<->subagents cycle.
    from core.agent.loop.run import transcript_text

    body = transcript_text(RunOutcome(trace_id=trace_id, status=status, output=output or ""))
    shown = _capped(body if reader else _without_note_citations_at_the_end(body))
    with fence.use(session):
        body = reader_data(name, shown) if reader else fence.escape(shown)
    stop = stopped_line(status, stopped_by)
    lines = (f"Background · {name} · {status}", *((stop,) if stop else ()), *((stuck,) if stuck else ()), body, *((cited,) if cited else ()))
    return "\n\n".join(lines)


#: What runs once a task's report is in the thread: `core.agent.subagents.followup.after_a_report`, put here by `core.agent.loop.bootstrap.register_hooks`. A slot and
#: not an import, because `followup` reads reports through `core.agent.subagents.join`, which imports this module.
_after_report: Callable[[sqlite3.Connection, str], None] | None = None


def on_report(fn: Callable[[sqlite3.Connection, str], None] | None) -> None:
    global _after_report
    _after_report = fn


#: One delivery at a time in this process, so its deliveries do a leg's retry work once.
#: NOT WHAT MAKES A REPORT ONCE: a CLI `resume` delivers the leg it records where it runs,
#: beside the door's follower, and each process has a lock of its own — `_append_once` is
#: that, under the store's write lock.
_DELIVERING = threading.Lock()


def deliver_leg(conn: sqlite3.Connection, outcome) -> dict:
    """Write ONE thread row for the leg of a subagent that just ended. Idempotent. A `finish`.

    The row is `kind='subagent'` and carries the subagent's own trace: a terminal leg writes
    the report, a parked leg a card bubble with status `needs_approval`, so the existing
    `settle_turn` rewrite by trace closes it on a deny, an expiry or a stop without knowing
    subagents exist. Keyed on `(trace_id, leg)`, the leg being the run's `resumed_count` (the row's own
    `leg`, migration 139): a leg is written once, whatever legs before it were or were not.

    DEFERRED WHILE A FOREGROUND TURN IS LIVE (`foreground_busy`), so the order in the thread is
    Q, A, then the report — and deferred on a thread of its own, because this runs as a
    `finish`: waiting here would hold the subagent's own `done` frame, and the door's relay of
    it, behind a turn it has nothing to do with. A conversation deleted meanwhile refuses the
    row, and the report is dropped — the delete already stopped this run.
    """
    trace_id = getattr(outcome, "trace_id", "")
    # THE TASK'S GRANTS END WITH ITS LAST LEG, here and before any deferral: the report can
    # wait behind a foreground turn, the web the owner allowed "until the task ends" cannot
    # outlive it. A parked or unfinished leg keeps them (`release_grants_of`), and a stuck
    # light leg keeps the web for the retry its delivery starts (`_release_if_not_retried`).
    release_grants_of(conn, trace_id)
    row = conn.execute("SELECT conversation_id, parent_trace_id FROM runs WHERE trace_id = ?",
                       (trace_id,)).fetchone()
    if row is None or not row["parent_trace_id"] or not row["conversation_id"]:
        return {}
    conversation = row["conversation_id"]
    if not foreground_busy(conn, conversation):
        return _deliver_now(conn, conversation, outcome)
    path = conn.execute("PRAGMA database_list").fetchone()[2]

    def _later() -> None:
        with contextlib.closing(_connect(path)) as own:
            _wait_out_the_foreground(own, conversation)
            # EVERY REPORT HELD BEHIND THE TURN GOES IN IN THE ORDER ITS TASK ENDED, by whichever held delivery wakes first: the thread, and the follow-up
            # that reads it, are then not in the order the waiting threads happened to wake. Each write is once (`_append_once`).
            for owed in _owed_in_order(own, conversation, outcome):
                with contextlib.suppress(Exception):
                    _deliver_now(own, conversation, owed)

    threading.Thread(target=_later, name=f"deliver-{trace_id[:8]}", daemon=True).start()
    return {"deferred": True}


def _owed_in_order(conn: sqlite3.Connection, conversation: str, outcome) -> list:
    """The legs of this conversation's tasks that have ended and have no row yet, in the order they ended, `outcome`'s own among them."""
    unsettled = ", ".join("?" * len(cancel_mod.UNSETTLED))
    try:
        owed = [RunOutcome(trace_id=r["trace_id"], status=r["status"] or "error", output=r["output"] or "") for r in conn.execute(
            f"SELECT c.trace_id, c.status, c.output FROM runs c WHERE c.conversation_id = ? AND c.parent_trace_id IS NOT NULL "
            f"AND c.status NOT IN ({unsettled}) AND NOT EXISTS (SELECT 1 FROM messages m WHERE m.trace_id = c.trace_id AND m.kind = ? "
            "AND m.leg = COALESCE(c.resumed_count, 0)) ORDER BY COALESCE(c.ended_ts, 0), c.trace_id",
            (conversation, *cancel_mod.UNSETTLED, KIND))]
    except sqlite3.Error:
        owed = []
    trace_id = getattr(outcome, "trace_id", "")
    return owed if any(o.trace_id == trace_id for o in owed) else [*owed, outcome]


#: How many times `_deliver_now` reads the row again when THE SAME LEG was closed underneath its write.
#: A leg is closed once (a parked leg stopped, denied or expired), so the second read is stable and
#: the bound is the backstop against a loop, not a limit anyone meets. A resume landing in the gap
#: is NOT a reason to read again: it starts the next leg and closes nothing under this one.
_MOVED_READS = 3


def _deliver_now(conn: sqlite3.Connection, conversation: str, outcome) -> dict:
    """Write the leg's row from what the ledger says about THAT LEG AT THE WRITE: one read, one
    write, and the write refuses to land on a read the ledger has since closed underneath it, so the
    read is made again.

    The case this is for: a parked leg's card reads `needs_approval`, the owner's stop closes the
    run (`approvals.close_paused_run`: the run `cancelled`, then `sessions.settle_turn` rewriting
    the leg's card), and only then does the card's row get written. `settle_turn` found nothing to
    rewrite, so the thread would offer an approval on a run that is over, for ever.

    A resume landing in the same gap is the other case, and it is left alone: it moves
    `resumed_count` and closes nothing under the leg read, whose card is still the right row.

    THE READ MADE AGAIN IS OF A LEG CLOSED UNDER ITS CARD, and it is written as the closer's own rewrite of
    a card would have left it (`_read_then_write`'s `closed`), so the two orders of one end read alike."""

    for attempt in range(_MOVED_READS):
        made = _read_then_write(conn, conversation, outcome, closed=attempt > 0)
        if made is not None:
            return made
    logger.warning("the report of %s kept being outrun by its run's own status; not written",
                   getattr(outcome, "trace_id", ""))
    return {}


def _read_then_write(conn: sqlite3.Connection, conversation: str, outcome, *,
                     closed: bool = False) -> dict | None:
    """`_deliver_now`'s one attempt. None when the leg it read was closed before it was written.

    `closed` says this read follows one whose leg was closed under its card. Such a leg did not end on its
    own: its row is the closer's sentence and status as `settle_turn` leaves a card, with no pages listed
    and no stuck-task retry, which an expiry (it ends `error`) would otherwise start for a light task.
    """

    trace_id = getattr(outcome, "trace_id", "")
    # THE ROW'S WORD, NEVER THE CALLER'S: `finish_run` may have turned an `ok` into
    # `cancelled`, and the thread must say what the ledger says. A row still `queued` or
    # `running` is a leg that has not ended, whatever the caller holds — a resume that lost
    # its claim to another comes here with an `error` for a run that is still working — so it
    # delivers nothing; the leg's real end is delivered when it comes.
    row = conn.execute("SELECT title, status, output, resumed_count, anchor_message_id, cancel_requested_by "
                       "FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    if row is None or row["status"] in cancel_mod.UNSETTLED:
        return {}
    status = row["status"] or outcome.status
    # The row's output too: a caller holding a resume that lost its claim holds that resume's
    # sentence, not the leg's words.
    output = row["output"] or getattr(outcome, "output", "") or ""
    parked = status in cancel_mod.PARKED
    closed = closed and not parked
    # THE PAGES THE TASK READ, FROM ITS OWN TRACE — never the model's word for them. A card
    # bubble is a question, not a report, and lists none: they come with the leg's end.
    sources = () if parked or closed else sources_mod.fetched(conn, trace_id)
    read = not (parked or closed) and reader_mod.received(conn, trace_id)
    text = output if closed else report_text(row["title"] or "", status, output, trace_id,
                                             sources=sources, reader=read, session=conversation, stopped_by=row["cancel_requested_by"])
    leg = int(row["resumed_count"] or 0)
    with _DELIVERING:
        # The cheap read first, so a leg already delivered does no retry work; the read that
        # decides is `_append_once`'s.
        if _delivered(conn, trace_id, leg):
            return {"delivered": False}
        # THE ONE PLACE A STUCK LIGHT TASK IS RETRIED: its terminal leg's first delivery.
        stuck = None if parked or closed else _stuck_line_beside_the_report(conn, trace_id)
        if stuck:
            text = report_text(row["title"] or "", status, output, trace_id, stuck=stuck,
                               sources=sources, reader=read, session=conversation, stopped_by=row["cancel_requested_by"])
        try:
            wrote = _append_once(conn, conversation, trace_id, leg, text,
                                 status="needs_approval" if parked else status,
                                 anchor=row["anchor_message_id"], seen=row["status"])
        except sqlite3.IntegrityError:
            if sessions_mod.get(conn, conversation) is not None:
                raise
            return {}
        if wrote is None:
            return None
    if wrote and not (parked or closed):
        _release_if_not_retried(conn, trace_id)
        # THE PARENT ANSWERS ONCE ITS LAST TASK STILL GOING HAS ENDED, in a turn of its own (`core.agent.subagents.followup`).
        if _after_report is not None:
            _after_report(conn, trace_id)
    return {"delivered": wrote}


def _release_if_not_retried(conn: sqlite3.Connection, trace_id: str) -> None:
    """The web key a stuck light leg kept for a retry that did not start, released now.

    `deliver_leg` releases BEFORE the retry is tried — the release cannot wait behind a
    deferred report — so for a stuck light leg it keeps the `sub:` key on
    `should_escalate`'s prediction. The retry's compare-and-swap can still refuse (the turn
    at its limit or stopped, its conversation deleted), or the try can fail; then no leg is
    left to end the task, and "until the task ends" is now. A leg whose retry started keeps
    it: the retry's own terminal leg releases it.
    """
    try:
        if not escalate_mod.ended_stuck_on_light(conn, trace_id):
            return
        retried = escalated_to(conn, trace_id) is not None
    except sqlite3.OperationalError:
        retried = False                 # a store behind 093 has no retry to wait for
    if not retried:
        release_grants_of(conn, trace_id, retry_decided=True)


def _delivered(conn: sqlite3.Connection, trace_id: str, leg: int) -> bool:
    return conn.execute("SELECT 1 FROM messages WHERE trace_id = ? AND kind = ? AND leg = ?",
                        (trace_id, KIND, leg)).fetchone() is not None


def _append_once(conn: sqlite3.Connection, conversation: str, trace_id: str, leg: int,
                 text: str, *, status: str, anchor: int | None,
                 seen: str) -> bool | None:
    """Append leg `leg`'s row unless another delivery already has; say whether this one did.
    None when that same leg was closed since the text was written from `seen`, its status.

    THE READ AND THE WRITE UNDER ONE WRITE LOCK (`BEGIN IMMEDIATE`), because the delivery
    racing this one may be in another process, where `_DELIVERING` does not reach. Both
    read "not delivered" before either wrote; a stuck leg's retry work, between that read
    and the append, then gave the second time to read a branch tip past the first's report,
    and the thread announced one retry twice. Under the lock the second waits out the
    first's commit and reads its row. The tip is read under it too, so the row hangs where
    the branch now ends. `sessions.append`'s own `with conn:` commits this transaction, or
    rolls it back when it raises; a transaction the caller left open is committed first, as
    that append always did.

    THE LEG'S STATUS IS READ UNDER IT TOO, because the text was written from a read made
    before it. A stop, a deny or an expiry closes a parked run and rewrites its card in ONE
    transaction on this same lock (`approvals.close_paused_run`): one that commits first is
    seen here and the text is made again; one that commits after finds this row and rewrites it.
    Either way the thread and the ledger end up saying the same thing.

    ONLY THE SAME LEG COUNTS: the run's `resumed_count` still equals `leg` and its status is not
    `seen`. A resume that landed in the gap has moved `resumed_count` on, and the row is written
    as read, as it always was: leg `leg` happened and its row is owed.
    """

    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        if _delivered(conn, trace_id, leg):
            conn.rollback()
            return False
        now = conn.execute("SELECT status, resumed_count FROM runs WHERE trace_id = ?",
                           (trace_id,)).fetchone()
        if now is None or (int(now["resumed_count"] or 0) == leg and now["status"] != seen):
            conn.rollback()
            return None
        tip = _branch_tip(conn, conversation, anchor)
        written = sessions_mod.append(conn, conversation, "assistant", text, trace_id=trace_id,
                                      status=status, kind=KIND, parent_id=tip, move_head_from=tip, leg=leg)
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise
    _vouch_for(conn, conversation, written.id, trace_id, text)
    return True


def _vouch_for(conn: sqlite3.Connection, conversation: str, message_id: int, trace_id: str, text: str) -> None:
    """Ask the sentinel for the receipt of the report just committed, which names the task, and store it. Asked with no lock held. Never raises: a report with no receipt is read as outside text,
    which it is anyway."""
    try:
        provenance.stamp_report(conn, message_id, conversation, trace_id, text)
    except Exception as exc:                                              # noqa: BLE001
        logger.warning("the receipt of a task's report was not stored (%s)", type(exc).__name__)


def _branch_tip(conn: sqlite3.Connection, conversation: str,
                anchor: int | None) -> int | None:
    """Where a report hangs: the tip of the branch below its anchor, newest child each step.

    NOT THE HEAD. The head is where the owner is looking, and they may have walked back to an
    earlier turn while the task ran; a report placed there would fork the tree at that node.
    The report goes to the end of the branch its parent turn is on, and the caller moves the
    head only if the owner was already at that end (`sessions.append(move_head_from=)`).
    With no anchor — a run not started from a thread — the head is the tip, as before.
    """
    node = None
    if anchor is not None:
        found = conn.execute("SELECT id FROM messages WHERE id = ? AND session_id = ?",
                             (anchor, conversation)).fetchone()
        node = found["id"] if found is not None else None
    if node is None:
        head = conn.execute("SELECT head_id FROM sessions WHERE id = ?",
                            (conversation,)).fetchone()
        return head["head_id"] if head is not None else None
    for _ in range(100_000):
        child = conn.execute(
            "SELECT id FROM messages WHERE parent_id = ? AND session_id = ? "
            "ORDER BY id DESC LIMIT 1", (node, conversation)).fetchone()
        if child is None:
            break
        node = child["id"]
    return node


def finish_here():
    """The `finish` a subagent's launch takes in THIS process: `deliver_leg` on a host with
    no room, `None` in the room — whose door delivers instead, by following the trace."""

    return None if runtime.service_role() == "agent" else deliver_leg
