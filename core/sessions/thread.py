"""The message tree: appending a turn, the head path, and the pause bubble a resumed leg answers into.

`core.sessions.store` re-exports every name here.
"""

from __future__ import annotations

import json
import logging
import sqlite3

from core.runs import cancel as cancel_mod
from core.runs import inbox as inbox_mod
from core.runs import capped as capped_mod
from core.runs import stopfacts as stopfacts_mod
from core.runs import refusal as refusal_mod
from core.security import provenance
from core.sessions import blocks as blocks_mod
from core.sessions import clean as clean_mod
from core.sessions import compacthistory as compacthistory_mod
from core.sessions import images as images_mod
from core.sessions import outcome as outcome_mod
from core.sessions import titles as titles_mod
from core.sessions import transcript as transcript_mod
from core.sessions.store import MAX_HISTORY_TURNS, Message
from core.types import now_ms

logger = logging.getLogger(__name__)


__all__ = ["INHERIT", "append", "append_answer", "append_before", "retract", "adopt_steers", "strand_steers", "mark_not_delivered", "head_path", "tree_of", "set_head", "message",
           "supersede_preamble", "settle_turn", "pause_bubble", "answer_in_place",
           "messages_of", "history", "history_without", "history_entries", "history_for_compaction"]

#: No cut by row count (`history_without`).
UNBOUNDED = 1_000_000

#: `append(parent_id=...)`'s default, the conversation's head; `None` is a real parent (the root), so a
#: distinct value means "use the head".
INHERIT: object = object()


def append(conn: sqlite3.Connection, session_id: str, role: str, content: str, *,
           trace_id: str | None = None, status: str | None = None,
           replaces_id: int | None = None, parent_id=INHERIT,
           kind: str | None = None, move_head_from=INHERIT,
           compaction_boundary_id: int | None = None, leg: int | None = None, origin: dict | None = None) -> Message:
    """Add a turn under the conversation's current head (or `parent_id`), and become the new head.

    `seq` is allocated in the insert's transaction: a unique arrival stamp, not the order. Parentage
    (`parent_id`) is the order, and `head_path` walks it. A fork is this one call with an explicit
    `parent_id`, so the head moves and the replacement lands atomically. The turn records its label
    (`messages.ns`), known only here.

    `compaction_boundary_id` is the last message a `kind="compaction"` row's summary covers (migration 095).
    `leg` keys a background task's row (migration 139): one row per `(trace_id, leg)` for `kind="subagent"`.
    `origin` is the receipt the console already holds (`core.security.provenance`); this asks the sentinel for
    nothing, and a row with no receipt reads as outside text.
    """
    now = now_ms()
    with conn:
        # The write lock first, so the seq and head below are read under it; outside a transaction another
        # writer could take the same seq (`tests/sessions/test_append_race.py`). A caller already in one holds
        # the lock.
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        row = conn.execute(
            "SELECT COALESCE(MAX(seq), -1) + 1 AS next FROM messages WHERE session_id = ?",
            (session_id,)).fetchone()
        if parent_id is INHERIT:
            # The head inside the transaction, so two concurrent turns do not become siblings by accident.
            head = conn.execute("SELECT head_id FROM sessions WHERE id = ?",
                                (session_id,)).fetchone()
            parent_id = head["head_id"] if head is not None else None
        # The namespace is recorded with the turn: `runs.ns` is where the answer ran; `sessions.ns` is the
        # nullable fallback. A question in an unrouted conversation is placed below by its answer, else stays
        # NULL.
        cur = conn.execute(
            "INSERT INTO messages (session_id, seq, role, content, trace_id, status, "
            "created_ms, parent_id, replaces_id, ns, kind, compaction_boundary_id, leg, origin) "
            "VALUES (?,?,?,?,?,?,?,?,?,"
            " COALESCE((SELECT r.ns FROM runs r WHERE r.trace_id = ?),"
            "          (SELECT s.ns FROM sessions s WHERE s.id = ?)), ?, ?, ?, ?)",
            (session_id, int(row["next"]), role, content, trace_id, status, now,
             parent_id, replaces_id, trace_id, session_id, kind, compaction_boundary_id, leg,
             json.dumps(origin) if origin else None))
        if parent_id is not None:
            # The question is placed by the answers it received, the same statement as migration 070's pass 3.
            # `COUNT(DISTINCT c.ns) = 1` over every child: a question two brains answered belongs to neither.
            # `role = 'assistant'`: re-asked questions are children too and carry no namespace yet.
            # `trace_id IS NULL`: only a turn with no run of its own is placed by its answer; otherwise this
            # would overwrite the namespace its run set (`reindex` does not repair `ns`).
            # `sessions.ns IS NULL`: a declared brain wins (pass 2 before pass 3).
            # `c.kind IS NULL`: a background task's report never places a question.
            conn.execute(
                "UPDATE messages SET ns = ("
                "  SELECT c.ns FROM messages c"
                "   WHERE c.parent_id = messages.id AND c.ns IS NOT NULL"
                "     AND c.role = 'assistant' AND c.kind IS NULL"
                "   GROUP BY c.parent_id HAVING COUNT(DISTINCT c.ns) = 1)"
                " WHERE id = ? AND trace_id IS NULL"
                "   AND (SELECT s.ns FROM sessions s WHERE s.id = messages.session_id) IS NULL",
                (parent_id,))
        if move_head_from is INHERIT:
            conn.execute("UPDATE sessions SET updated_ms = ?, head_id = ? WHERE id = ?",
                         (now, cur.lastrowid, session_id))
        else:
            # The head moves only if the owner is where the row lands (`core/agent/subagents/delivery._branch_tip`),
            # in this transaction, so a view changed meanwhile is kept.
            conn.execute(
                "UPDATE sessions SET updated_ms = ?, head_id = CASE WHEN head_id IS ? "
                "THEN ? ELSE head_id END WHERE id = ?",
                (now, move_head_from, cur.lastrowid, session_id))
        # An untitled conversation takes its first message as its title, at no model cost; never a task's
        # report.
        if kind is None:
            conn.execute(
                "UPDATE sessions SET title = ?, title_source = 'derived' "
                "WHERE id = ? AND (title IS NULL OR title = '')",
                (titles_mod.title_from(content), session_id))
            # A name that says nothing ("hi") gives way to the first message that says something; derived
            # only.
            if role == "user":
                fresh = titles_mod.title_from(content)
                if not titles_mod.is_thin(fresh):
                    named = conn.execute("SELECT title, title_source FROM sessions WHERE id = ?", (session_id,)).fetchone()
                    if named is not None and named["title_source"] in (None, "derived") and titles_mod.is_thin(named["title"] or ""):
                        conn.execute("UPDATE sessions SET title = ?, title_source = 'derived' WHERE id = ? "
                                     "AND (title_source IS NULL OR title_source = 'derived')", (fresh, session_id))
    found = conn.execute("SELECT * FROM messages WHERE id = ?", (cur.lastrowid,)).fetchone()
    return Message.from_row(found)


def append_before(conn: sqlite3.Connection, session_id: str, before_id: int, role: str, content: str, *,
                  trace_id: str | None = None, status: str | None = None, kind: str | None = None,
                  compaction_boundary_id: int | None = None) -> Message:
    """A row placed in front of `before_id`: it takes that row's parent and becomes its parent, so the thread
    reads it first and the head does not move. Used for a run's answer so far when the owner's message
    arrived, and a late compaction divider (`core.compaction.adapters.background`). Its `created_ms` sits just
    before that row's, since the chat orders by it. Another conversation's row is appended."""
    before = conn.execute("SELECT parent_id, created_ms FROM messages WHERE id = ? AND session_id = ?",
                          (before_id, session_id)).fetchone()
    if before is None:
        return append(conn, session_id, role, content, trace_id=trace_id, status=status, kind=kind, compaction_boundary_id=compaction_boundary_id)
    parent = conn.execute("SELECT created_ms FROM messages WHERE id = ?", (before["parent_id"],)).fetchone() \
        if before["parent_id"] is not None else None
    created = max(int(before["created_ms"]) - 1, int(parent["created_ms"]) if parent else 0)
    with conn:
        seq = conn.execute("SELECT COALESCE(MAX(seq), -1) + 1 AS next FROM messages WHERE session_id = ?",
                           (session_id,)).fetchone()["next"]
        cur = conn.execute(
            "INSERT INTO messages (session_id, seq, role, content, trace_id, status, created_ms, parent_id, kind, compaction_boundary_id, ns) "
            "VALUES (?,?,?,?,?,?,?,?,?,?, COALESCE((SELECT r.ns FROM runs r WHERE r.trace_id = ?),"
            "                                      (SELECT s.ns FROM sessions s WHERE s.id = ?)))",
            (session_id, seq, role, content, trace_id, status, created, before["parent_id"], kind, compaction_boundary_id, trace_id, session_id))
        conn.execute("UPDATE messages SET parent_id = ? WHERE id = ?", (cur.lastrowid, before_id))
        conn.execute("UPDATE sessions SET updated_ms = ? WHERE id = ?", (now_ms(), session_id))
    return Message.from_row(conn.execute("SELECT * FROM messages WHERE id = ?", (cur.lastrowid,)).fetchone())


def retract(conn: sqlite3.Connection, session_id: str, message_id: int) -> None:
    """Take back a row written a moment ago that no run is going to read: the door wrote a message and the run it was for stopped taking
    messages in that instant. The head steps back to the row's parent, so the thread reads as if it was never written."""
    with conn:
        row = conn.execute("SELECT parent_id FROM messages WHERE id = ? AND session_id = ?", (message_id, session_id)).fetchone()
        if row is None:
            return
        conn.execute("UPDATE sessions SET head_id = ? WHERE id = ? AND head_id = ?", (row["parent_id"], session_id, message_id))
        conn.execute("UPDATE messages SET parent_id = ? WHERE parent_id = ?", (row["parent_id"], message_id))
        images_mod.forget(conn, message_id)
        conn.execute("DELETE FROM messages WHERE id = ?", (message_id,))


def adopt_steers(conn: sqlite3.Connection, message_ids: list[int], *, into_trace: str | None = None, anchor_id: int | None = None) -> None:
    """Turn messages sent to a run that ended without reading them into ordinary questions. Several waiting
    are one question (`anchor_id` the last); the earlier go to `into_trace`, not replayed twice."""
    if not message_ids:
        return
    marks = ",".join("?" * len(message_ids))
    with conn:
        conn.execute(f"UPDATE messages SET trace_id = NULL, kind = NULL WHERE kind = 'steer' AND id IN ({marks})", message_ids)
        earlier = [i for i in message_ids if i != anchor_id]
        if into_trace and earlier:
            conn.execute(f"UPDATE messages SET trace_id = ? WHERE id IN ({','.join('?' * len(earlier))})", [into_trace, *earlier])


def mark_not_delivered(conn: sqlite3.Connection, message_ids: list[int]) -> None:
    """Messages the owner sent that no run read and nothing carries on with: ordinary rows of theirs that the thread says were never read, so they can send them again."""
    if message_ids:
        with conn:
            conn.execute(f"UPDATE messages SET trace_id = NULL, kind = NULL, status = 'not_delivered' WHERE kind = 'steer' "
                         f"AND id IN ({','.join('?' * len(message_ids))})", message_ids)


def strand_steers(conn: sqlite3.Connection, trace_id: str) -> int:
    """A run ended and nothing will carry on with what the owner sent it unread: each message is marked `not_delivered`. Every way a run can end passes here or through
    `chat.turn`'s bookkeeping, which carries on with them instead; a message marked `Sent` is never left that way. Answers how many."""
    left = inbox_mod.leftovers(conn, trace_id)
    mark_not_delivered(conn, [s.message_id for s in left if s.message_id is not None])
    return len(left)


def _the_message_that_moved_on(conn: sqlite3.Connection, session_id: str, asked_id: int, trace_id: str) -> int | None:
    """The first newer owner question after the run's own on the head's path: where a late answer goes in
    front of. None when nothing was said since or the question is off the head's path. Only an ordinary user
    row of another turn counts."""
    path = [dict(row) for row in head_path(conn, session_id, limit=2000)]
    ids = [row["id"] for row in path]
    if asked_id not in ids:
        return None
    for row in path[ids.index(asked_id) + 1:]:
        if row["role"] == "user" and row["kind"] is None and row["trace_id"] != trace_id:
            return int(row["id"])
    return None


def append_answer(conn: sqlite3.Connection, session_id: str, content: str, *, trace_id: str,
                  status: str, asked_id: int | None = None, **placement) -> Message:
    """Append a run's ending as an assistant turn; a pause is written from the run's row at the write.

    A pause is read and written under one write lock, so a run a stop, deny or expiry closed in the gap gets
    the closer's sentence and status (as `settle_turn` would), not an approval offer on a finished run. A run
    a resume already claimed keeps the pause for that leg to answer in place (`answer_in_place`). `placement`
    is `append`'s `parent_id` and `move_head_from`. `asked_id` is the run's question: a newer owner question
    gets the ending in front of it (`append_before`), and the head stays.
    """
    def write(text: str, ended: str) -> Message:
        moved_on = None if placement or asked_id is None else _the_message_that_moved_on(conn, session_id, asked_id, trace_id)
        if moved_on is not None:
            return append_before(conn, session_id, moved_on, "assistant", text, trace_id=trace_id, status=ended)
        return append(conn, session_id, "assistant", text, trace_id=trace_id, status=ended, **placement)

    if status not in cancel_mod.PARKED:
        return write(content, status)
    if conn.in_transaction:
        conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        now = conn.execute("SELECT status, output FROM runs WHERE trace_id = ?",
                           (trace_id,)).fetchone()
        if now is not None and now["status"] not in (*cancel_mod.PARKED, *cancel_mod.UNSETTLED):
            content, status = now["output"] or content, now["status"]
        # `append`'s own `with conn:` commits this transaction, or rolls it back when it raises.
        return write(content, status)
    except BaseException:
        if conn.in_transaction:
            conn.rollback()
        raise


def head_path(conn: sqlite3.Connection, session_id: str, *,
              limit: int = 500) -> list[sqlite3.Row]:
    """The visible conversation: the walk from the head back to the root, in order, in one recursive query.

    With a null head (empty, pre-048, or head deleted: `ON DELETE SET NULL`) it falls back to `seq` order,
    never empty. A head naming a missing message cannot exist: foreign keys are on (`migrations.connect`),
    pinned in `tests/sessions/test_branching.py`.
    """
    head = conn.execute("SELECT head_id FROM sessions WHERE id = ?", (session_id,)).fetchone()
    head_id = head["head_id"] if head is not None else None
    if head_id is None:
        return conn.execute(
            "SELECT * FROM messages WHERE session_id = ? ORDER BY seq LIMIT ?",
            (session_id, limit)).fetchall()
    return conn.execute(
        "WITH RECURSIVE walk(id, depth) AS ("
        "  SELECT id, 0 FROM messages WHERE id = ? AND session_id = ?"
        "  UNION ALL"
        "  SELECT m.parent_id, walk.depth + 1 FROM messages m JOIN walk ON m.id = walk.id"
        "   WHERE m.parent_id IS NOT NULL AND walk.depth < ?"
        ") SELECT m.* FROM walk JOIN messages m ON m.id = walk.id ORDER BY walk.depth DESC",
        (head_id, session_id, limit)).fetchall()


def tree_of(conn: sqlite3.Connection, session_id: str, *,
            limit: int = 500) -> list[Message]:
    """Every message in the conversation, abandoned branches included, which a branch picker needs."""
    rows = conn.execute(
        "SELECT * FROM messages WHERE session_id = ? ORDER BY seq LIMIT ?",
        (session_id, limit)).fetchall()
    return [Message.from_row(r) for r in rows]


def set_head(conn: sqlite3.Connection, session_id: str, message_id: int) -> bool:
    """Look at a different branch. Refuses a message that is not in this conversation."""
    with conn:
        changed = conn.execute(
            "UPDATE sessions SET head_id = ?, updated_ms = ? WHERE id = ? AND EXISTS "
            "(SELECT 1 FROM messages WHERE id = ? AND session_id = ?)",
            (message_id, now_ms(), session_id, message_id, session_id))
    return changed.rowcount > 0


def message(conn: sqlite3.Connection, session_id: str, message_id: int) -> Message | None:
    """One message, scoped to its conversation. SECURITY: ids arrive over the wire, and a lookup by id alone
    would let one conversation fork another's history.
    """
    row = conn.execute("SELECT * FROM messages WHERE id = ? AND session_id = ?",
                       (message_id, session_id)).fetchone()
    return Message.from_row(row) if row is not None else None


def supersede_preamble(conn: sqlite3.Connection, replaced: Message, text: str) -> str:
    """What the cloud model must be told about a superseded turn, since its own memory cannot be rewound.

    `--resume` continues the `claude` CLI's conversation and cannot stop at a message boundary, so the prompt
    says the turn was replaced. The local path needs none: `history()` walks the head path. Both are driven in
    `tests/sessions/test_branching.py`. Empty when the replaced turn produced nothing to remember.
    """
    old = " ".join((replaced.content or "").split())
    if not old:
        return ""
    # A cap, not a summary: 400 characters identifies the question; the model holds the full text.
    if len(old) > 400:
        old = old[:400].rstrip() + "…"
    same = " ".join((text or "").split()) == " ".join((replaced.content or "").split())
    if same:
        return ("I am asking you to answer my previous question again, from scratch. "
                "Your earlier answer to it did not work for me — do not repeat it, and do "
                "not refer back to it. The question was:")
    return (f"I am REPLACING something I said earlier in this conversation. The message "
            f"«{old}» no longer counts, and neither does your answer to it. Disregard both "
            f"and answer what follows instead:")


def settle_turn(conn: sqlite3.Connection, trace_id: str, content: str,
                status: str, *, held: tuple[str, ...] = ("needs_approval",)) -> bool:
    """Rewrite a conversation's pause bubble once its run has been decided, so it no longer offers a decision.

    Only an assistant row for this trace still in one of the `held` pauses (`needs_approval` by default), or a
    background task's card (always written `needs_approval`). An answer is never overwritten.

    SECURITY: a task's card is a report row whose receipt covers its words, so a rewrite drops the receipt and
    asks for one over the new words after commit (`provenance.stamp_report`), else the line would taint the
    chat; one not given now is asked at the next start (`provenance.stamp_reports`).
    """
    marks = ",".join("?" * len(held))
    where = (f"WHERE trace_id = ? AND role = 'assistant' "
             f"AND (status IN ({marks}) OR (kind = 'subagent' AND status = 'needs_approval'))")
    with conn:
        reports = conn.execute(f"SELECT id, session_id FROM messages {where} AND kind = 'subagent'", (trace_id, *held)).fetchall()
        changed = conn.execute(
            "UPDATE messages SET content = ?, status = ?, origin = CASE WHEN kind = 'subagent' THEN NULL ELSE origin END " + where,
            (content, status, trace_id, *held))
        if changed.rowcount:
            conn.execute(
                "UPDATE sessions SET updated_ms = ? WHERE id IN "
                "(SELECT session_id FROM messages WHERE trace_id = ?)",
                (now_ms(), trace_id))
    for row in reports:
        try:
            provenance.stamp_report(conn, int(row[0]), row[1], trace_id, content)
        except Exception as exc:                                              # noqa: BLE001
            logger.warning("the receipt of a task's rewritten card was not stored (%s); the next start asks again", type(exc).__name__)
    # A CLOSED CARD MAY FREE THE CHAT IT HELD (a deny, an expiry, a stop): what waited for it is told (`outcome.turn_ended`). A rewrite that is still a pause frees nothing.
    if changed.rowcount and status not in cancel_mod.PARKED:
        outcome_mod.turn_ended(conn, trace_id)
    return bool(changed.rowcount)


def pause_bubble(conn: sqlite3.Connection, trace_id: str) -> int | None:
    """The row a resumed leg's ending is written into: this run's newest parked answer, never a task's card
    (`kind IS NULL`). None when the run wrote no pause.
    """
    marks = ",".join("?" * len(cancel_mod.PARKED))
    row = conn.execute(
        f"SELECT id FROM messages WHERE trace_id = ? AND role = 'assistant' "
        f"AND kind IS NULL AND status IN ({marks}) ORDER BY id DESC LIMIT 1",
        (trace_id, *cancel_mod.PARKED)).fetchone()
    return int(row["id"]) if row is not None else None


def answer_in_place(conn: sqlite3.Connection, trace_id: str, content: str,
                    status: str) -> int | None:
    """Write a resumed run's ending into the pause bubble it answers; its id, or None.

    The answer belongs under the question that asked for it, so it takes the bubble's place: same id, parent
    and `created_ms`, no head move, no title, no namespace recompute (`runs.ns` is fixed at start). The search
    index follows the text (`messages_au`, migration 070). One statement picks and writes the row, so a stop
    or deny that settled the bubble first leaves nothing to overwrite (as `settle_turn`).
    """
    marks = ",".join("?" * len(cancel_mod.PARKED))
    with conn:
        found = conn.execute(
            f"UPDATE messages SET content = ?, status = ? WHERE id = ("
            f"  SELECT id FROM messages WHERE trace_id = ? AND role = 'assistant' "
            f"  AND kind IS NULL AND status IN ({marks}) ORDER BY id DESC LIMIT 1) "
            f"RETURNING id, session_id",
            (content, status, trace_id, *cancel_mod.PARKED)).fetchone()
        if found is None:
            return None
        conn.execute("UPDATE sessions SET updated_ms = ? WHERE id = ?",
                     (now_ms(), found["session_id"]))
    return int(found["id"])


def _took_ms_by_trace(conn: sqlite3.Connection, traces: list[str]) -> dict[str, int]:
    """Each run's wall time (`ended_ts - started_ts`) in one query; a run that never settled is absent."""
    if not traces:
        return {}
    marks = ",".join("?" * len(traces))
    out: dict[str, int] = {}
    for row in conn.execute(
            f"SELECT trace_id, started_ts, ended_ts FROM runs WHERE trace_id IN ({marks})",
            traces).fetchall():
        if row["started_ts"] is not None and row["ended_ts"] is not None:
            out[row["trace_id"]] = max(int(row["ended_ts"]) - int(row["started_ts"]), 0)
    return out


def _steered(conn: sqlite3.Connection, messages: list[Message]) -> None:
    """Where each message the owner sent while a run went stands (`Message.steer`): read from the inbox, so a reload, a second tab and a phone draw what the tab that sent
    it does."""
    sent = [m for m in messages if m.kind == "steer"]
    for m in messages:
        if m.status == "not_delivered" and m.role == "user":
            m.steer = "not_delivered"
    if not sent:
        return
    marks = ",".join("?" * len(sent))
    taken = {int(r["message_id"]): r["taken_ms"] is not None for r in conn.execute(
        f"SELECT message_id, taken_ms FROM run_inbox WHERE message_id IN ({marks})", [m.id for m in sent])}
    for m in sent:
        m.steer = "read" if taken.get(m.id) else "sent"


def messages_of(conn: sqlite3.Connection, session_id: str, *, limit: int = 500) -> list[Message]:
    """The stored conversation on the visible branch (the walk from the head), with each turn's reasoning.

    One extra query for the whole session, not one per message. `tree_of` returns abandoned branches too; the
    API sends both.
    """
    rows = head_path(conn, session_id, limit=limit)
    messages = [Message.from_row(r) for r in rows]

    _steered(conn, messages)
    shown = images_mod.listed(conn, [m.id for m in messages if m.role == "user"])
    for m in messages:
        m.images = shown.get(m.id, [])
    traces = [m.trace_id for m in messages if m.trace_id]
    if not traces:
        return messages
    stopped = stopfacts_mod.read_many(conn, [m.trace_id for m in messages if m.trace_id and m.role == "assistant" and m.status == cancel_mod.STATUS])
    for m in messages:
        if m.trace_id in stopped and m.role == "assistant":
            m.stopped = stopped[m.trace_id]
    capped = capped_mod.read_many(conn, [m.trace_id for m in messages if m.trace_id and m.role == "assistant" and m.status == "ok" and not m.kind])
    for m in messages:
        if m.trace_id in capped and m.role == "assistant" and m.status == "ok" and not m.kind:
            m.capped = capped[m.trace_id]
    thoughts = transcript_mod.reasoning_by_trace(conn, traces)
    work = transcript_mod.work_by_trace(conn, traces)
    took = _took_ms_by_trace(conn, traces)
    refusals = refusal_mod.read_many(conn, [m.trace_id for m in messages if m.trace_id and m.status in ("refused", "error")])
    for message in messages:
        if message.trace_id:
            message.thinking = thoughts.get(message.trace_id, [])
            message.work = work.get(message.trace_id, [])
            message.refusal = refusals.get(message.trace_id)
            if took.get(message.trace_id) is not None:
                message.took_ms = took[message.trace_id]
    return messages


def history(conn: sqlite3.Connection, session_id: str, *,
            turns: int = MAX_HISTORY_TURNS) -> tuple[dict, ...]:
    """The prior conversation, shaped for a model client, on the visible branch only.

    Excludes turns with no answer: a `needs_approval` status line is not something the model said. Walking the
    head path makes an abandoned branch absent for a local model; the cloud path relies on
    `supersede_preamble` (`tests/sessions/test_branching.py`). A `kind="compaction"` divider is not replayed
    (`history_without` replays the snapshot). Row ids are dropped; `history_for_compaction` keeps them.
    """
    return tuple(d for d, _ in history_for_compaction(conn, session_id, turns=turns))


def history_without(conn: sqlite3.Connection, session_id: str, asked_id: int | None, *,
                    turns: int = MAX_HISTORY_TURNS, starting: str | None = None) -> tuple[dict, ...]:
    """`history` less the question a run is answering, each earlier turn carrying what its run did
    (`core.sessions.blocks`).

    The question is found by its row, never its place: a run that waited may read later rows. `None` leaves
    every row in. `starting` is the run being started, whose adopted rows (`adopt_steers`) its question holds.
    """
    return tuple(d for d, row_id in history_entries(conn, session_id, turns=turns, starting=starting) if asked_id is None or row_id != asked_id)


def history_entries(conn: sqlite3.Connection, session_id: str, *, turns: int = MAX_HISTORY_TURNS,
                    starting: str | None = None) -> tuple[tuple[dict, int | None], ...]:
    """What a run is handed: each message paired with its thread row (`None` for a dropped head's digest).

    A conversation with a transcript is not cut by row count (a sliding window would move the prefix); one
    without keeps its window.
    """
    window = UNBOUNDED if blocks_mod.has_blocks(conn, session_id) else turns
    return blocks_mod.expand(conn, session_id, images_mod.attach(conn, _with_origins(conn, history_for_compaction(conn, session_id, turns=window))), starting)


def history_for_compaction(conn: sqlite3.Connection, session_id: str, *,
                           turns: int = MAX_HISTORY_TURNS
                           ) -> tuple[tuple[dict, int | None], ...]:
    """`history`'s entries, each paired with its stored row id (`None` for the dropped-head digest).

    For `POST .../compact`, which must name the id where its summarised middle ends
    (`compaction_boundary_id`). The head-path walk stays here and `compacthistory` gets plain rows, which
    avoids an import cycle.
    """
    rows = head_path(conn, session_id)
    # Start clean: the model's context begins after the newest message then; the owner still sees earlier
    # turns (`core.sessions.clean`).
    cut = clean_mod.floor(conn, session_id)
    return compacthistory_mod.history_for_compaction([r for r in rows if r["seq"] > cut], turns=turns)


def _with_origins(conn: sqlite3.Connection, entries: tuple[tuple[dict, int | None], ...]) -> tuple[tuple[dict, int | None], ...]:
    """Each user row, task report and summary of `entries` with its `origin` beside `role` and `content`, for
    the sentinel before replay (`core.agent.loop.threadorigin`); never rendered into a prompt. Only where a sentinel
    is configured.

    SECURITY: a row with no receipt carries `NO_ORIGIN`; nothing about a row's age, place or kind is trusted,
    only the sentinel's MAC (`provenance.backfill` vouched for older rows once). A dropped head's digest
    summarises rows that may be anyone's, so with no receipt it is outside text that taints the turn."""
    ids = [row_id for _, row_id in entries if row_id is not None]
    if not entries or not provenance.enforced():
        return entries
    by_id = {int(r["id"]): r for r in conn.execute(
        f"SELECT id, session_id, role, kind, origin, trace_id, content FROM messages WHERE id IN ({','.join('?' * len(ids))})", ids)} if ids else {}
    summary = {**provenance.NO_ORIGIN, "source": provenance.SOURCE_SUMMARY}
    out, judged = [], set()
    for message, row_id in entries:
        row = by_id.get(row_id) if row_id is not None else None
        if row_id is None and message.get("role") == "user":
            out.append(({**message, "origin": dict(summary, role="user")}, row_id))      # the digest of what was dropped from the head
            continue
        report = row is not None and row["kind"] == "subagent"
        # A row that replays as more than one message (a report is a call and its result) is judged once, on the first.
        if row is None or (row["role"] != "user" and not report) or row_id in judged:
            out.append((message, row_id))
            continue
        judged.add(row_id)
        stored = provenance.parse(row["origin"])
        if stored is not None:
            origin = {**stored, "role": row["role"], "seq": int(row["id"])}
        else:
            origin = {**provenance.NO_ORIGIN, "role": row["role"], "seq": int(row["id"]), "trace": row["trace_id"] or "",
                      **({"kind": provenance.CHILD} if report else {})}
        if report:
            # What the receipt covers is the row as the thread stores it, which is not the words the replay hands the model (a fence is put round them).
            origin["sha256"] = provenance.digest(row["content"] or "")
        out.append(({**message, "origin": origin}, row_id))
    return tuple(out)
