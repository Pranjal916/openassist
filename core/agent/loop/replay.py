"""Durable execution by event-log replay: append each completed step, replay to resume.

Mid-conversation, a resume loads the last `checkpoints` row. At the door, before anything was sent, it
executes fresh on the route that was recorded, never one re-derived today that the tap did not authorise.
"""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass

from core.runs.cancel import PARKED, STATUS as STOPPED, UNSETTLED
from core.runs.replay_rows import last_checkpoint
from core.agent.loop import route_gate
from core.db import events as events_db
from core.memory.wiring import door_for
from core.security import decision_mac, route_binding
from core.types import new_id, now_ms
from core.security.audit import ROUTE_GATE_SPAN
from core.util.fingerprint import sha256_hex

__all__ = ["checkpoint", "last_checkpoint", "history", "ResumePlan", "plan_resume",
           "make_checkpointer", "retrieved_set_manifest", "checkpoint_the_pause", "prior_usage",
           "record_crash_terminal", "claim_resume", "latest_decision", "approval_for"]


@dataclass(frozen=True)
class ResumePlan:
    trace_id: str
    kind: str          # "local" | "fresh" | "none"
    reason: str
    ns: str = "work"
    adapter: str = ""
    task: str = ""
    session_id: str | None = None
    messages: list[dict] | None = None
    pending_approval: dict | None = None
    resumed_count: int = 0
    #: The model the run spoke to, so a swap while parked cannot hand another model this transcript; None lets the resumer pick.
    model: str | None = None
    #: The caps the paused run had (the `Caps()` defaults are the unattended budget); None for an old row.
    cap_max_tokens: int | None = None
    cap_max_tool_calls: int | None = None
    cap_max_wall_s: float | None = None
    #: Whether the run went over `models.chain` rather than a pick, from the recorded route (invariant 6).
    was_chain: bool = False
    #: Whether the run was routed to stay here, from the recorded route (None for a legacy row); never from
    #: `runs.adapter`, which names the last member to answer.
    local_only: bool | None = None
    #: Status and stop request when the plan was read; `claim_resume` claims only from exactly these.
    status: str = ""
    cancel_requested_ms: int | None = None

    @property
    def resumable(self) -> bool:
        return self.kind != "none"


def checkpoint(conn: sqlite3.Connection, trace_id: str, kind: str, payload) -> int:
    """Append one checkpoint; the sequence is allocated in the same transaction as the write."""
    with conn:
        row = conn.execute(
            "SELECT COALESCE(MAX(seq), 0) FROM checkpoints WHERE trace_id = ?", (trace_id,)
        ).fetchone()
        seq = int(row[0]) + 1
        conn.execute(
            "INSERT INTO checkpoints (trace_id, seq, kind, payload, ts) VALUES (?, ?, ?, ?, ?)",
            (trace_id, seq, kind, json.dumps(payload, default=str), now_ms()),
        )
    return seq


def make_checkpointer(conn: sqlite3.Connection):
    def write(trace_id: str, kind: str, payload) -> None:
        checkpoint(conn, trace_id, kind, payload)

    return write


def history(conn: sqlite3.Connection, trace_id: str) -> list[dict]:
    rows = conn.execute(
        "SELECT seq, kind, ts, LENGTH(payload) AS size FROM checkpoints "
        "WHERE trace_id = ? ORDER BY seq",
        (trace_id,),
    ).fetchall()
    return [{"seq": r["seq"], "kind": r["kind"], "ts": r["ts"], "bytes": r["size"]} for r in rows]


def approval_for(conn: sqlite3.Connection, trace_id: str, span_id: str | None) -> dict | None:
    """The approvals row for one paused call, matched on the span, so one call's decision cannot authorise another."""
    if not span_id:
        return None
    # With the fingerprint: the gateway spends a tap only on matching arguments (`amended_sha256` is the
    # owner's edit). `decision_mac.matches` needs the held call to recompute it. Same trace only.
    row = conn.execute(
        "SELECT a.id, a.trace_id, a.span_id, a.ns, a.decision, a.decided_at, a.tool, a.rule, "
        "       a.input_digest, a.input_sha256, a.cwd, a.amended_json, a.amended_sha256, "
        "       a.decided_mac, a.scope, p.arguments "
        "FROM approvals a LEFT JOIN approval_previews p "
        "  ON p.span_id = a.span_id AND p.trace_id = a.trace_id "
        "WHERE a.trace_id = ? AND a.span_id = ? ORDER BY a.id DESC LIMIT 1",
        (trace_id, span_id),
    ).fetchone()
    return dict(row) if row is not None else None


def latest_decision(conn: sqlite3.Connection, trace_id: str) -> dict | None:
    """The newest decided approval of this trace this process can vouch for (`decision_mac.vouches`), as a resumed
    frame or a reopened trace carries it.

    Not span-matched. The cell can write this database, so a forged row must not be announced as the
    owner's tap: only when none verifies is the newest returned, `decision_verified: false`.
    """
    rows = decision_mac.decided_rows(conn, trace_id)
    if not rows:
        return None

    def newest(row: dict) -> tuple[int, int]:
        return _stamp(row["decided_at"]), _stamp(row["id"])

    pick = max((row for row in rows if row["verified"]), key=newest, default=None)
    return decision_mac.shown(pick if pick is not None else max(rows, key=newest))


def _stamp(value) -> int:
    """An integer column the room may have written as anything else; 0 when it is not one."""
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return 0


def _opt_int(value) -> int | None:
    """A cap column, or None when the row predates it. A stored 0 is not a cap of zero."""
    try:
        return int(value) or None
    except (TypeError, ValueError, OverflowError):
        return None


def _opt_float(value) -> float | None:
    try:
        return float(value) or None
    except (TypeError, ValueError):
        return None


def plan_resume(conn: sqlite3.Connection, trace_id: str, *,
                sending_refused: bool = False) -> ResumePlan:
    """Work out whether and how a run can be continued.

    `sending_refused=True` continues without sending anything, so a denied gate means "not that way".
    """
    row = conn.execute(
        "SELECT trace_id, task, ns, adapter, status, session_id, model, route, "
        "cap_max_tokens, cap_max_tool_calls, cap_max_wall_s, memory_used, "
        "cancel_requested_ms, "
        "COALESCE(resumed_count, 0) AS resumed_count FROM runs WHERE trace_id = ?",
        (trace_id,),
    ).fetchone()
    if row is None:
        return ResumePlan(trace_id, "none", "no such run")
    # THE ROOM WRITES THIS COLUMN TOO, and SQLite keeps 'abc' in an INTEGER column as text: a count that is not a whole number is a row nothing here can read, not an exception.
    try:
        resumed_count = int(row["resumed_count"])
    except (TypeError, ValueError, OverflowError):
        return ResumePlan(trace_id, "none", "this run's resume count is not a number, so it is not resumed",
                          ns=row["ns"], adapter=row["adapter"], task=row["task"])

    # `runs.route` is written once, so `chain` is the original dispatch; malformed reads as a pick (fail closed).
    try:
        recorded = json.loads(row["route"]) if row["route"] else None
    except (TypeError, ValueError):
        recorded = None
    recorded = recorded if isinstance(recorded, dict) else {}
    was_chain = bool(recorded.get("chain"))
    local_only = (bool(recorded["local_only"])
                  if isinstance(recorded.get("local_only"), bool) else None)

    if row["status"] == "ok":
        return ResumePlan(trace_id, "none", "run already completed successfully",
                          ns=row["ns"], adapter=row["adapter"], task=row["task"])
    # A stop on an unfinished run stands; resuming a `cancelled` run supersedes the stop on purpose.
    if row["status"] in (*UNSETTLED, *PARKED) and row["cancel_requested_ms"]:
        return ResumePlan(trace_id, "none",
                          "this run was asked to stop before it ended; resuming it would "
                          "undo the stop",
                          ns=row["ns"], adapter=row["adapter"], task=row["task"])

    messages = last_checkpoint(conn, trace_id, "messages")
    pending = last_checkpoint(conn, trace_id, "pending_approval")
    pending = pending if isinstance(pending, dict) else None
    if pending is not None and pending.get("done"):
        pending = None
    # A stop outlives the approval it interrupted: a cancelled run is not continued through that call.
    if pending is not None and row["status"] == STOPPED:
        return ResumePlan(
            trace_id, "none",
            "this run was stopped while a call waited on its approval; the stop stands over "
            "the approval — ask again to run it",
            ns=row["ns"], adapter=row["adapter"], task=row["task"])

    # The checkpoint is what was asked, not permission: its call runs without re-authorising, and some
    # callers carry no decision (a 3am job's crash recovery), so an undecided pause is not resumable.
    decided = approval_for(conn, trace_id, (pending or {}).get("span_id"))
    if pending is not None and (decided is None or not decided.get("decided_at")):
        return ResumePlan(
            trace_id, "none",
            "this run is paused on an action a human has not decided yet"
            + (f" (approval #{decided['id']})" if decided else
               " — and no approval row exists for it, which is stranger still"),
            ns=row["ns"], adapter=row["adapter"], task=row["task"])
    # The cell can write this database but not `decided_mac` (its key is in `console.env` and `sentinel.env`, not
    # `agent.env`). Where the key is held an unverifiable row is refused; in the room the guard binds on the re-presented tag.
    if pending is not None and not decision_mac.matches(
            {**decided, "cwd": decided.get("cwd") or pending.get("cwd") or ""},
            arguments=pending.get("arguments")):
        return ResumePlan(
            trace_id, "none", route_gate.why_unverified(decided, "call", route_gate.CALL_REMEDY),
            ns=row["ns"], adapter=row["adapter"], task=row["task"])
    if pending is not None and decided.get("decision") == "denied":
        # Denied: the run continues only where a card deny wrote the skip marker ("refused by you"); else it stops.
        if not pending.get("skipped"):
            return ResumePlan(
                trace_id, "none",
                f"the action this run paused on was denied (approval #{decided['id']})",
                ns=row["ns"], adapter=row["adapter"], task=row["task"])

    common = dict(
        ns=row["ns"] or "work", adapter=row["adapter"] or "",
        task=row["task"] or "", session_id=row["session_id"],
        pending_approval=pending,
        resumed_count=resumed_count,
        model=row["model"] or None,
        cap_max_tokens=_opt_int(row["cap_max_tokens"]),
        cap_max_tool_calls=_opt_int(row["cap_max_tool_calls"]),
        cap_max_wall_s=_opt_float(row["cap_max_wall_s"]),
        was_chain=was_chain,
        local_only=local_only,
        status=row["status"] or "",
        cancel_requested_ms=row["cancel_requested_ms"],
    )

    # A route-level pause: nothing was sent, so resume executes fresh on the recorded route; fail closed.
    if (row["status"] == "needs_approval" and pending is None
            and not (isinstance(messages, list) and messages) and not row["session_id"]):

        gate = approval_for(conn, trace_id, ROUTE_GATE_SPAN)
        if gate is not None:
            # `route_gate` checks decided, the signature over the route, then the word; keyed approvals need adapter and model to agree.
            gate["route_sha256"] = route_binding.route_sha256(conn, trace_id)
            why = route_gate.refusal(gate, sending_refused=sending_refused)
            if not why and gate.get("decision") == "approved" and decision_mac.key():
                why = route_binding.route_drift(conn, trace_id)
            if why:
                return ResumePlan(trace_id, "none", why, ns=row["ns"],
                                  adapter=row["adapter"], task=row["task"])
            if gate.get("decision") == "denied":
                # Denied, and still answerable on this machine: the deny IS the caller's decision.
                return ResumePlan(trace_id, "fresh",
                                  "sending refused — answering on this machine instead",
                                  **common)
            return ResumePlan(trace_id, "fresh",
                              "grant approved — execute on the recorded route",
                              **common)

    if isinstance(messages, list) and messages:
        return ResumePlan(trace_id, "local", f"{len(messages)} checkpointed messages",
                          messages=messages, **common)
    return ResumePlan(
        trace_id, "none",
        "no checkpoint and no session id — this run predates checkpointing, or died "
        "before its first turn completed",
        **common,
    )


def prior_usage(conn: sqlite3.Connection, trace_id: str) -> tuple[int, int, float]:
    """`(tokens, tool calls, active wall-clock seconds)` spent by every prior leg: the seed a resumed leg continues from.

    From `events` (invariant 11), in units (migration 149) or older rows' token sums. Wall clock sums the
    leg-ending rows (`status NOT IN ('ok', 'truncated')`; `claim_resume` writes one, so paused time is
    never counted). Raises on a database error: reading zero would reset the caps.
    """
    tokens = conn.execute(
        f"SELECT {events_db.units_sum()} AS n FROM events "
        "WHERE trace_id = ? AND kind = 'model_call'", (trace_id,)).fetchone()
    calls = conn.execute(
        "SELECT COUNT(*) AS n FROM events WHERE trace_id = ? AND kind = 'tool_call'",
        (trace_id,)).fetchone()
    wall = conn.execute(
        "SELECT COALESCE(SUM(latency_ms), 0) AS n FROM events WHERE trace_id = ? "
        "AND kind = 'model_call' AND status NOT IN ('ok', 'truncated')",
        (trace_id,)).fetchone()
    return (int(tokens["n"] or 0), int(calls["n"] or 0), float(wall["n"] or 0) / 1000.0)


def record_crash_terminal(conn: sqlite3.Connection, trace_id: str) -> None:
    """Write the leg-ending row a killed process could not, so `prior_usage` counts its wall clock (the startup sweep calls it).

    From the latest leg-ending row to the trace's last write. Raises on a database error.
    """
    boundary = conn.execute(
        "SELECT MAX(ts) AS ts FROM events WHERE trace_id = ? AND kind = 'model_call' "
        "AND status NOT IN ('ok', 'truncated')", (trace_id,)).fetchone()
    boundary_ts = boundary["ts"] if boundary and boundary["ts"] is not None else None
    if boundary_ts is None:
        row = conn.execute(
            "SELECT started_ts FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
        boundary_ts = int(row["started_ts"]) if row and row["started_ts"] is not None \
            else None
    if boundary_ts is None:
        return
    last = conn.execute(
        "SELECT MAX(ts) AS ts FROM events WHERE trace_id = ? AND ts > ?",
        (trace_id, boundary_ts)).fetchone()
    last_ts = last["ts"] if last and last["ts"] is not None else None
    if last_ts is None or last_ts <= boundary_ts:
        return
    with conn:
        conn.execute(
            "INSERT INTO events (trace_id, span_id, kind, ts, latency_ms, status) "
            "VALUES (?, ?, 'model_call', ?, ?, 'error')",
            (trace_id, new_id(), last_ts, int(last_ts - boundary_ts)))


def claim_resume(conn: sqlite3.Connection, plan: ResumePlan, *,
                 from_crash: bool = False) -> bool:
    """The resume's first write, a compare-and-swap; True when this resume owns the leg.

    `running` only where status and stop request are still what `plan` read, so a stop or a second resume
    makes this one run nothing. The stop request is cleared here only. A running run is claimed only `from_crash`.
    """
    if plan.status in UNSETTLED and not from_crash:
        return False
    with conn:
        claimed = conn.execute(
            "UPDATE runs SET status = 'running', ended_ts = NULL, cancel_requested_ms = NULL, "
            "cancel_requested_by = NULL, inbox_closed_ms = NULL, resumed_count = COALESCE(resumed_count, 0) + 1 "
            "WHERE trace_id = ? AND status = ? AND cancel_requested_ms IS ?",
            (plan.trace_id, plan.status, plan.cancel_requested_ms)).rowcount == 1
        if claimed:
            _stamp_the_resume(conn, plan.trace_id)
    return claimed


def _stamp_the_resume(conn: sqlite3.Connection, trace_id: str) -> None:
    conn.execute(
        "INSERT INTO events (trace_id, span_id, kind, ts, latency_ms, status) "
        "VALUES (?, ?, 'model_call', ?, 0, 'resumed')",
        (trace_id, new_id(), now_ms()),
    )


def retrieved_set_manifest(conn, memory_used: list[dict]) -> dict:
    """The retrieved-note set as identities, for reconstruction, not tamper-proofing."""
    entries = []
    door = door_for(conn)
    for used in memory_used or []:
        sha256, nbytes = door.note_identity(used.get("ns"), used.get("path"))
        entries.append({
            "ns": used.get("ns"), "path": used.get("path"),
            "sha256": sha256, "bytes": nbytes,
        })
    entries.sort(key=lambda e: (str(e["ns"]), str(e["path"])))
    listing = "\n".join(f"{e['ns']}/{e['path']}:{e['sha256']}:{e['bytes']}" for e in entries)
    return {"notes": entries,
            "set_sha256": sha256_hex(listing),
            "count": len(entries)}


def checkpoint_the_pause(conn: sqlite3.Connection, trace_id: str, system_prompt: str,
                         memory_used: list[dict]) -> None:
    """Freeze what a cloud-ask tap authorises: the prompt bytes and the retrieved-set identities, as two checkpoints."""
    checkpoint(conn, trace_id, "system_prompt", system_prompt)
    checkpoint(conn, trace_id, "retrieved_set", retrieved_set_manifest(conn, memory_used))
