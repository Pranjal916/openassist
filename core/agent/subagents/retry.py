"""A stuck light task is retried once, as a sibling on the chat chain.

Split out of `core/agent/subagents/tasks.py` past its 600-line ceiling
(the module-size limit) — a whole second subject from the spawn
itself: deciding whether a task that ended stuck on a light model gets one retry, inserting
that retry's row beside it, and starting it wherever this process starts runs.

`spawn`, `follower`, `runbus`, `replay` and `route` are imported inside functions:
each imports this module back. `delivery` imports this module at its own module
level; nothing here imports `delivery` back.
"""

from __future__ import annotations

import sqlite3
import threading

from core.runs import cancel as cancel_mod
from core.runs.subagent_rows import schema_ready
from core.agent.subagents import escalate as escalate_mod
from core.agent.subagents._shared import (
    KIND, spawn_limit, SPEC_CHECKPOINT, BRIEF_FRAME, SpawnRefused, _children, _at_the_limit,
    kept_scope, spec_payload, _db_path_of, _deliver_from_the_row, _start_on_this_process,
)
from core.types import new_id, now_ms
import logging
from core.clients import cell as cell_client

__all__ = ["escalated_to", "create_escalation_row", "escalate_if_stuck"]

_STUCK_MARKS = ", ".join("?" * len(escalate_mod.STUCK_STATUSES))

#: The retry's compare-and-swap. The stuck task's own row is the template — same turn, same
#: spawn call, same depth, title, conversation and anchor — so the retry is a sibling the tree
#: draws beside it and its report hangs under the same turn.
_RETRY_CAS = (
    "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, source, "
    "conversation_id, parent_trace_id, parent_span_id, depth, title, effort, route_why, "
    "anchor_message_id, escalated_from, mode, plan_approved) "
    "SELECT ?, ?, s.ns, s.tier, '', ?, 'queued', ?, s.conversation_id, s.parent_trace_id, "
    "       s.parent_span_id, s.depth, s.title, 'standard', ?, s.anchor_message_id, "
    "       s.trace_id, s.mode, s.plan_approved "
    "FROM runs s JOIN runs p ON p.trace_id = s.parent_trace_id "
    f"WHERE s.trace_id = ? AND s.status IN ({_STUCK_MARKS}) AND s.cancel_requested_ms IS NULL "
    "AND s.escalated_from IS NULL "
    "AND NOT EXISTS (SELECT 1 FROM runs e WHERE e.escalated_from = s.trace_id) "
    "AND p.status <> 'cancelled' AND p.cancel_requested_ms IS NULL "
    "AND EXISTS (SELECT 1 FROM sessions c WHERE c.id = s.conversation_id) "
    "AND (SELECT COUNT(*) FROM runs k WHERE k.parent_trace_id = s.parent_trace_id) < ?")


def escalated_to(conn: sqlite3.Connection, trace_id: str) -> str | None:
    """The retry started for this stuck task, or None: the one row naming it `escalated_from`."""
    row = conn.execute("SELECT trace_id FROM runs WHERE escalated_from = ?",
                       (trace_id,)).fetchone()
    return row["trace_id"] if row is not None else None


def create_escalation_row(conn: sqlite3.Connection, stuck_trace_id: str, *, task: str,
                          route_why: str, trace_id: str | None = None) -> str:
    """Insert a stuck task's retry, `queued`, beside it, and answer its trace. The retry's CAS.

    NOT THE SPAWN'S CAS. `create_row` requires a parent that is still going, and a stuck task
    usually ends long after its turn answered — so this one asks, in the same statement, only
    what makes a retry wrong: the task did not end stuck, somebody stopped it, it is itself a
    retry or was already retried (migration 093's unique index backstops that one), its turn
    was stopped or ended cancelled, its conversation is gone, or its turn has started
    `spawn_limit()` tasks — the retry counts toward them. Raises `SpawnRefused` naming which.
    """
    child = trace_id or new_id()
    try:
        with conn:
            applied = conn.execute(_RETRY_CAS, (
                child, task[:4000], now_ms(), KIND, route_why, stuck_trace_id,
                *escalate_mod.STUCK_STATUSES, spawn_limit())).rowcount
    except sqlite3.IntegrityError:
        applied = 0            # a concurrent retry won the unique index
    if not applied:
        raise SpawnRefused(*_why_no_retry(conn, stuck_trace_id))
    return child


def _why_no_retry(conn: sqlite3.Connection, trace_id: str) -> tuple[str, str]:
    """Which of the retry CAS's conditions failed, as `(code, the report's reason)`.

    A deleted conversation is named before a stopped turn: deleting one stops its turns, and
    the deletion is what the owner did."""
    row = conn.execute(
        "SELECT s.status, s.escalated_from, s.cancel_requested_ms AS stopped, "
        "       s.conversation_id, s.parent_trace_id, p.status AS parent_status, "
        "       p.cancel_requested_ms AS parent_stopped, "
        "       EXISTS (SELECT 1 FROM sessions c WHERE c.id = s.conversation_id) AS chat "
        "FROM runs s LEFT JOIN runs p ON p.trace_id = s.parent_trace_id "
        "WHERE s.trace_id = ?", (trace_id,)).fetchone()
    if row is None or not row["parent_trace_id"]:
        return "spawn-stopped", "there is no background task to retry"
    if row["escalated_from"]:
        return "spawn-escalated", "this was already the retry"
    if escalated_to(conn, trace_id):
        return "spawn-escalated", "it was already retried once"
    if row["stopped"]:
        return "spawn-stopped", "you stopped it"
    if row["status"] not in escalate_mod.STUCK_STATUSES:
        return "spawn-stopped", f"it ended {row['status']}, not stuck"
    if not row["chat"]:
        return "spawn-stopped", "its conversation was deleted"
    if row["parent_stopped"] or row["parent_status"] == cancel_mod.STATUS:
        return "spawn-stopped", "the turn that started it was stopped"
    limit = spawn_limit()
    if _children(conn, row["parent_trace_id"]) >= limit:
        return "spawn-limit", _at_the_limit(limit)
    return "spawn-stopped", "it could not be retried"


def escalate_if_stuck(conn: sqlite3.Connection, trace_id: str) -> str | None:
    """Retry a stuck light task once, on the chat chain; answer its report's "stuck:" line.

    None for every leg that is not an `effort=light` task ended stuck — the report then says
    nothing about being stuck. Otherwise the line, whatever happened: "stuck: <reason> —
    retrying once on your chat models" when the retry started (or already had), "stuck:
    <reason>" when `subagentescalate.should_escalate` or the CAS said no — a policy deny among
    them, which would only be denied again on a bigger model.

    CALLED WHERE A TERMINAL LEG IS DELIVERED (`_deliver_now`, through
    `_stuck_line_beside_the_report`), under `_DELIVERING`, after the check that this leg has
    not been delivered: once per stuck leg in this process, and the CAS
    makes it once per stuck task across processes, followers and boot catch-ups. The room
    delivers nothing (`finish_here`), so this runs in the door or on a host, and the retry is
    launched from there the way that process launches runs (`_launch_escalation`).
    """
    from core.agent.loop import replay as replay_mod
    from core.security.turn import MintRefused
    from core.agent.subagents import route as subagentroute
    from core.agent.subagents.spawn import SubagentSpec, parent_request, request_for

    try:
        if not schema_ready(conn) or not escalate_mod.ended_stuck_on_light(conn, trace_id):
            return None
        ok, reason = escalate_mod.should_escalate(conn, trace_id)
        if not ok:
            return escalate_mod.stuck_line(reason, retrying=False)
        if escalated_to(conn, trace_id):
            return escalate_mod.stuck_line(reason, retrying=True)
        row = conn.execute("SELECT status, output, title, raw_prompt, task, parent_trace_id, "
                           "conversation_id FROM runs WHERE trace_id = ?",
                           (trace_id,)).fetchone()
        kept = replay_mod.last_checkpoint(conn, trace_id, SPEC_CHECKPOINT)
        kept = kept if isinstance(kept, dict) else {}
        try:
            scope = kept_scope(conn, trace_id, required=True)
        except MintRefused as exc:
            # EXPECTED AND HANDLED: no retry row exists yet, so nothing starts; the report says
            # so in its own words rather than through a traceback two frames up.
            logging.getLogger(__name__).warning(
                "subagents: the retry of stuck task %s was refused before it started (%s)",
                trace_id, exc)
            return escalate_mod.stuck_line(f"it was not retried: {exc}", retrying=False)
        spec = SubagentSpec(
            task=f"{_the_task_it_was_given(row)}\n\n"
                 f"{escalate_mod.tried_paragraph(row['status'], row['output'])}",
            title=row["title"] or "a background task", effort="standard",
            web=kept.get("web") is True, scope=scope)
        parent = parent_request(conn, row["parent_trace_id"])
        route = subagentroute.retry_route(parent, spec)
        child = create_escalation_row(conn, trace_id, task=spec.task, route_why=route.why)
    except SpawnRefused as exc:
        if escalated_to(conn, trace_id):        # a delivery in another process won the CAS
            return escalate_mod.stuck_line(reason, retrying=True)
        return escalate_mod.stuck_line(str(exc), retrying=False)
    except sqlite3.OperationalError as exc:
        # A STORE BEHIND 093 has no retry link: the report goes out as it always did. Any
        # other failure is raised as itself, for the delivery to log and write past.
        if "no such column" not in str(exc):
            raise
        return None
    replay_mod.checkpoint(conn, child, SPEC_CHECKPOINT, spec_payload(spec.effort, spec.web, spec.scope))
    request = request_for(spec, parent, route, trace_id=child)
    _launch_escalation(conn, child, request, row["conversation_id"])
    return escalate_mod.stuck_line(reason, retrying=True)


def _stuck_line_beside_the_report(conn: sqlite3.Connection, trace_id: str) -> str | None:
    """`escalate_if_stuck`, never in the way of the report it adds a line to.

    THE REPORT IS THE LEG'S GUARANTEE AND THE RETRY IS EXTRA. The call sits inside the
    delivery, before the append, so anything it raises — a plain bug in the rule, a store
    locked by another process at the CAS — would otherwise leave the thread with no report at
    all: out of `deliver_leg` into a CLI resume as a traceback, and into the deferred and
    followed deliveries' `suppress` with no word anywhere. So a failure here is logged, naming
    the task and what was raised, and the report goes out without a "stuck:" line it could
    not honestly fill. The retry is not tried again: the report is written, so the leg reads
    as delivered, and the header still says how the task ended.
    """
    try:
        return escalate_if_stuck(conn, trace_id)
    except Exception as exc:                                              # noqa: BLE001

        logging.getLogger(__name__).error(
            "subagents: the retry of stuck task %s failed (%s: %s); its report goes out "
            "without a retry", trace_id, type(exc).__name__, exc, exc_info=True)
        return None


def _the_task_it_was_given(row: sqlite3.Row) -> str:
    """The stuck task's own brief, as its spawn wrote it: the request text less `BRIEF_FRAME`'s
    head. `runs.task` is the compiled prompt once the run starts, so it is the fallback only."""
    head = BRIEF_FRAME.split("{task}", 1)[0].format(title=row["title"] or "")
    said = row["raw_prompt"] or ""
    return said[len(head):] if said.startswith(head) else (row["task"] or "")


def _launch_escalation(conn: sqlite3.Connection, child: str, request,
                       conversation: str | None) -> None:
    """Start the retry where this process starts runs.

    WITH A ROOM, THE ROOM RUNS IT and the door follows it: the same `POST /turn` a turn takes
    (`cell_client.post_turn`, the call `relay.launch_in_the_room` makes), then the follower
    every room-run subagent gets (`follow_in_the_room`), which delivers its legs. A room that
    could not be reached, or that never produced a readable HTTP response, is treated
    as a task the agent never took: the row is closed here and the follower delivers
    what it says. A refusal or an answer that would not parse may be a task the room is
    running, and the row decides; any other failure settles the row `error`.
    ON A HOST, this process (`_start_on_this_process`), as a spawn does.
    """
    from core.agent.loop import runbus as runbus_mod
    from core.security import turn as turn_mod
    from core.agent.subagents.follower import follow_in_the_room

    path = _db_path_of(conn)
    row = conn.execute("SELECT title, parent_trace_id, parent_span_id, depth FROM runs "
                       "WHERE trace_id = ?", (child,)).fetchone()
    label = f"background: {(row['title'] if row else '') or 'a retry'}"[:120]
    if cell_client.configured():
        # MINTED HERE, THE SAME WAY A RESUME IS: the console is trusted to name this
        # retry's lineage from its own database — the retry's row already carries the
        # stuck task's own parent_trace_id, parent_span_id and depth, the `_RETRY_CAS`
        # insert's own copy of them — stated here rather than left for the gateway's
        # `known` map to recall for a trace it has never minted a capability for at all.
        try:
            capability = turn_mod.begin_turn(
                child, parent_trace_id=(row["parent_trace_id"] if row else "") or "",
                parent_span_id=(row["parent_span_id"] if row else "") or "",
                depth=(row["depth"] if row else 0) or 0,
                scope=kept_scope(conn, child, required=True), session_id=conversation or "")
            cell_client.post_turn(request.to_dict(), kind=KIND, label=label,
                                  conversation_id=conversation, capability=capability)
        except (cell_client.CellUnavailable, turn_mod.MintRefused) as exc:
            # NO READABLE ANSWER IS NO AGENT: `core/clients/cell.py` maps every
            # `http.client.HTTPException` to `CellUnavailable` (`IncompleteRead` to
            # `CellRefused`, which the next arm catches), so no raw transport error can
            # arrive here — only "the agent is not answering" or "the turn was never
            # minted". With no valid HTTP response read, the agent may never have taken
            # the turn. Settling `error` lets the follower deliver the not-taken report.
            turn_mod.end_turn(child)        # never taken: the grant is ours
            runbus_mod.settle_run(conn, child, "error", f"the room did not take this task: {exc}")
        except (cell_client.CellRefused, ValueError):
            pass            # it answered, or its body would not parse: the row decides
        except Exception as exc:                                          # noqa: BLE001
            turn_mod.end_turn(child)        # never taken: the grant is ours
            runbus_mod.settle_run(conn, child, "error",
                                  f"the retry could not start: {type(exc).__name__}: {exc}")
        follow_in_the_room(path, child)
        return
    try:
        # THE RETRY'S OWN CAPABILITY, the way the agent branch mints it above: this runs inside
        # the stuck child's delivery, where only that child's depth-limited capability is
        # ambient and `/turns/child` would refuse it.
        own = turn_mod.begin_turn(
            child, parent_trace_id=(row["parent_trace_id"] if row else "") or "",
            parent_span_id=(row["parent_span_id"] if row else "") or "",
            depth=(row["depth"] if row else 0) or 0,
            scope=kept_scope(conn, child, required=True), session_id=conversation or "")
        _start_on_this_process(path, request, label=label, conversation_id=conversation,
                               capability=own)
    except Exception as exc:                                              # noqa: BLE001
        # NOTHING STARTED, and a queued row nobody runs is a task that reads "queued" for ever.
        runbus_mod.settle_run(conn, child, "error",
                              f"the retry could not start: {type(exc).__name__}: {exc}")
        threading.Thread(target=_deliver_from_the_row, args=(path, child),
                         name=f"deliver-{child[:8]}", daemon=True).start()
