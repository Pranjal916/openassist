"""Which of a turn's tool calls may run at the same time, and running them.

The answer is almost always no, by design: the approval chokepoint rests on the gate deciding before
anything runs, so `gate_the_group` returns `[]` unless every condition holds, and nothing executes until
every call came back plainly allowed. A stop cannot split a group in flight; acceptable because nothing
`parallel_safe` is irreversible (`tests/loop/test_cancel.py`).
"""

from __future__ import annotations

import contextvars
import json
from concurrent import futures

from core.agent import gate as loopgate
from core.agent import toolbox as tools_mod
from core.config import fence
from core.tools import registry
from core.runs.record import ToolResult
from core.db import migrate as migrations
from core.security import metered as metered_mod
from core.agent.subagents import tasks as subagents_mod
from core.inference.toolsummary import summarise

__all__ = ["fetch_together", "gate_the_group", "run_together"]


def gate_the_group(calls, task, ctx, workdir, *, into: dict,
                   authorize, unattended: bool = False,
                   influenced_by=(), offered=None, lineage: dict | None = None):
    """Ask the gate about a turn's calls, in order, while they might all run together.

    Returns the calls that may run concurrently, or `[]`. All must hold: more than one call; every tool
    `parallel_safe` (never an MCP tool); no duplicate call; every call offered; every decision plainly
    allowed. Gating stops at the first that is not, leaving decisions in `into` for the sequential loop,
    so `authorize` runs once per call. `unattended`, `offered` and `lineage` are carried because these are
    the calls' recorded decisions.
    """
    if len(calls) < 2:
        return []
    if not all(registry.parallel_safe(call.name) for call in calls):
        return []
    if any(registry.performer(call.name) == registry.GATEWAY for call in calls):
        # Gateway-performed calls are decided and performed in one trip; web reads go through `fetch_together`.
        return []
    signatures = {f"{c.name}:{json.dumps(c.arguments, sort_keys=True)}" for c in calls}
    if len(signatures) != len(calls):
        return []
    if any(loopgate.not_offered(call.name, offered) for call in calls):
        return []
    if any(call.name == tools_mod.LOAD_SKILL.name for call in calls):
        # A load narrows later calls, so nothing groups with it.
        return []
    if any(loopgate.narrowed(ctx.trace_id, call.name, offered) for call in calls):
        return []
    # A CALL THAT CANNOT BE READ is never asked about here: `authorize` would file its card before `loopgate.decide` refuses it (invariant 4).
    if any(tools_mod.unreadable(call.name, call.arguments or {}) for call in calls):
        return []
    lineage = lineage or {}
    for call in calls:
        decision = authorize(
            trace_id=ctx.trace_id, span_id=call.id, ns=task.ns, tool=call.name,
            tool_input=call.arguments, cwd=str(workdir),
            unattended=unattended, influenced_by=influenced_by,
            **lineage, **loopgate.declared_for(call.name, offered, lineage))
        into[call.id] = decision
        if decision.needs_approval or not decision.allowed:
            return []
    return list(calls)


def run_together(calls, task, ctx, workdir, *, wall: float, client, model,
                 conversation: str, decided: dict | None = None) -> dict:
    """Execute an allowed read-only group at once; span id -> `ToolResult`.

    A failure is that call's result, not the group's. `wall` is computed once and shared, so the group
    cannot outlive the limit. Each call runs under its own decision's posture.
    """
    out: dict = {}
    # Each read is announced before the group runs, in the model's order.
    for call in calls:
        metered_mod.tool_started(ctx.trace_id, call.id, call.name, summarise(call.name, call.arguments))
    with futures.ThreadPoolExecutor(max_workers=min(len(calls), 4)) as pool:
        running = {pool.submit(contextvars.copy_context().run, _one_read, call, task, ctx, workdir, wall,
                               client=client, model=model, conversation=conversation,
                               posture=getattr((decided or {}).get(call.id), "posture", None)): call
                   for call in calls}
        for future in futures.as_completed(running):
            call = running[future]
            try:
                out[call.id] = future.result()
            except Exception as exc:                                  # noqa: BLE001
                out[call.id] = ToolResult(f"{call.name} failed: {type(exc).__name__}: {exc}",
                                          "exception")
    return out


def _one_read(call, task, ctx, workdir, wall, *, client, model, conversation,
              posture=None) -> ToolResult:
    """One read-only tool on a pool thread, with its own SQLite connection (connections are not shared across threads).

    It runs in a copy of the run's context, or every gateway call is refused `G0:no-bearer`; the fence mark
    is named again (`fence.use`).
    """
    conn = migrations.connect()
    try:
        with fence.use(conversation or ctx.trace_id):
            return tools_mod.perform(
                call.name, call.arguments,
                conn=conn, ns=task.ns, cwd=workdir,
                client=client, model=model,
                trace_id=ctx.trace_id, span_id=call.id, approval_id=None,
                conversation=conversation, wall_s=wall, posture=posture)
    finally:
        conn.close()


def fetch_together(calls, task, ctx, workdir, *, conn, into: dict, done: dict, wall: float, conversation: str,
                   offered=None, unattended: bool = False, influenced_by=()) -> list:
    """A turn whose calls are all gateway-performed web reads, sent side by side; the calls it ran, or `[]`.

    Each is decided by the sentinel on its own and emitted by the sequential loop in the model's order, a
    pause or refusal filed as usual. Taint only rises, so order changes no answer. A pause on one does not
    stop others already running; a read that ran is never told it did not. Declined for fewer than two
    calls, any non-read, a duplicate, an unoffered or narrowed call, or an unapproved plan."""
    from core.agent.loop import mode as mode_mod

    if len(calls) < 2 or not all(registry.parallel_safe(c.name) and registry.performer(c.name) == registry.GATEWAY for c in calls):
        return []
    if len({f"{c.name}:{json.dumps(c.arguments, sort_keys=True)}" for c in calls}) != len(calls):
        return []
    if any(loopgate.not_offered(c.name, offered) or loopgate.narrowed(ctx.trace_id, c.name, offered) for c in calls):
        return []
    if any(tools_mod.unreadable(c.name, c.arguments or {}) for c in calls):
        return []
    if any(mode_mod.hold_for(conn, c, trace_id=ctx.trace_id, ns=task.ns, cwd=str(workdir), unattended=unattended, file=False)
           for c in calls):
        return []
    lineage = subagents_mod.lineage_of(conn, ctx.trace_id)
    declared = {c.id: loopgate.declared_for(c.name, offered, lineage, loopgate.reader_reads(conn, ctx.trace_id, lineage)) for c in calls}
    for call in calls:
        metered_mod.tool_started(ctx.trace_id, call.id, call.name, summarise(call.name, call.arguments))
    with futures.ThreadPoolExecutor(max_workers=min(len(calls), _AT_ONCE)) as pool:
        running = {pool.submit(contextvars.copy_context().run, _one_fetch, call, task, ctx, workdir, wall, conversation=conversation,
                               unattended=unattended,
                               influenced_by=influenced_by, lineage=lineage, declared=declared[call.id]): call for call in calls}
        for future in futures.as_completed(running):
            call = running[future]
            try:
                into[call.id], result = future.result()
            except Exception as exc:                                  # noqa: BLE001
                into[call.id], result = _FailedHere(), ToolResult(f"{call.name} failed: {type(exc).__name__}", "exception")
            if result is not None:
                done[call.id] = result
    return list(calls)


#: The most reads in flight at once: the cloud readers' share; a local reader still takes them one at a time (`pagereader`).
_AT_ONCE = 4


class _FailedHere:
    """The decision for a read whose thread failed before the gateway answered: allowed, so the failure is its result."""

    allowed, needs_approval, rule, reason = True, False, "", ""


def _one_fetch(call, task, ctx, workdir, wall, *, conversation, unattended, influenced_by, lineage, declared):
    """One gateway read on a pool thread, on its own connection (`_one_read`'s reason), under the session's fence mark."""
    conn = migrations.connect()
    got: dict = {}
    try:
        with fence.use(conversation or ctx.trace_id):
            decision = loopgate.at_the_gateway(call, conn=conn, ns=task.ns, trace_id=ctx.trace_id, workdir=workdir, done=got, wall_s=wall,
                                               unattended=unattended, influenced_by=influenced_by, lineage=lineage, declared=declared)
    finally:
        conn.close()
    return decision, got.get(call.id)
