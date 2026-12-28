"""Where a run stops: the cloud ask, the owner's hold, and the parking of a paused run.

`pause_sentence` is the one sentence a paused run says. `park_if_paused` stays importable from `run.py`
(`tests/loop/test_run_stage_seams.py`): a second pause calls it as `run_mod.park_if_paused`.
"""
from __future__ import annotations

from core.agent.loop.outcome import Cancelled, RunOutcome
from core.types import now_ms
from core.security import audit as audit_mod
from core.agent.loop import mode as mode_mod
from core.agent.loop import plan as plan_mod
from core.agent.loop import replay as replay_mod

__all__ = ["_pause_for_cloud_ask", "_hold_or_none", "park_if_paused", "pause_sentence"]


def _pause_for_cloud_ask(conn, spec, route, ctx, memory_used, principal, sink):
    """The cloud-ask stop: file the ask, checkpoint the prompt the tap authorises, park."""

    preview = spec.to_prompt()
    notes = len({item.get("path") for item in memory_used if isinstance(item, dict)
                 and item.get("path")})
    digest = (
        f"Send this prompt — and the {notes} memory note(s) above it — to "
        f"{route.model or route.adapter}, off this machine? Approving grants {principal} "
        f"standing use of that model.\n\n--- the prompt ---\n"
        + (preview[:600] + ("…" if len(preview) > 600 else "")))
    audit_mod.file_cloud_ask(
        conn, trace_id=ctx.trace_id, ns=route.ns, principal=principal, digest=digest,
        rule="cloud-ask-needs-grant")
    # What is approved is what is sent: prompt and notes are checkpointed and replayed after the tap.
    replay_mod.checkpoint_the_pause(conn, ctx.trace_id, ctx.system_prompt, memory_used)
    paused = ("Paused: answering this on a model off this machine needs your "
              "grant. Approve it in Approvals — the run continues by itself — or deny, and "
              "it stays local from here on.")
    # A stop before the ask was filed settles `cancelled` and closes the card.
    status, said = sink.finish_run(ctx.trace_id, "needs_approval", now_ms(), paused)
    return RunOutcome(ctx.trace_id, status, said, spec=spec, route=route)


async def _hold_or_none(conn, request, spec, route, ctx, memory_used, principal, sink,
                        on_plan, started_ts=0, budget=None):
    """The doors a run can stop at before spending (refusal, cancel hook, dry run, plan mode); a RunOutcome, or None."""
    if not route.allowed:
        sink.finish_run(ctx.trace_id, "refused", now_ms(), route.reason)
        return RunOutcome(ctx.trace_id, "refused", route.reason, spec=spec, route=route)

    # After `start_run` on purpose: a cancelled run that leaves no row cannot be asked about.
    if on_plan is not None:
        try:
            on_plan(spec, route, started_ts, memory_used)
        except Cancelled as exc:
            sink.finish_run(ctx.trace_id, "cancelled", now_ms(), str(exc))
            return RunOutcome(ctx.trace_id, "cancelled", str(exc), spec=spec, route=route)

    if request.dry_run:
        sink.finish_run(ctx.trace_id, "dry_run", now_ms(), None)
        return RunOutcome(ctx.trace_id, "dry_run", "", spec=spec, route=route)

    # Plan mode is this door (`core.agent.loop.mode`): it stops here, and the approval comes back as a new turn.
    if mode_mod.plan_pending(request):
        spec = await plan_mod.write_plan(conn, request, spec, route, ctx, sink, budget)
        status, said = sink.finish_run(ctx.trace_id, "needs_spec", now_ms(),
                                       "Waiting on your approval of the plan. Nothing has run.")
        return RunOutcome(ctx.trace_id, status, said, spec=spec, route=route)
    return None


def pause_sentence(tool: str) -> str:
    """What a paused run says, above the card that shows the command: what the tap does, no place, terminal or
    rule id. It says only what is always true of a deny: the call will not run.
    """
    return (f"Paused: {tool} needs your approval before it can run. "
            "Its card shows the exact action — one tap runs it and this "
            "answer continues; deny and it will not run.")

def park_if_paused(conn, trace_id: str, status: str, output: str, *,
                   unattended: bool = False) -> tuple[str, str]:
    """Did the gateway hold a call this turn, with someone to wait for? Read from the approvals row.

    An `ok` run would drop the approval into history, so this parks it. The checkpoint records what was
    asked, never permission. `unattended` returns early: there is nobody to park for.
    """
    if unattended:
        return status, output
    if not status.startswith("ok"):
        # A failed run is not a pause; `startswith` so `ok:rate_limited` still parks.
        return status, output
    row = conn.execute(
        "SELECT id, span_id, ns, tool, input_digest, input_sha256, cwd, reason FROM approvals "
        "WHERE trace_id = ? AND decided_at IS NULL ORDER BY id DESC LIMIT 1",
        (trace_id,),
    ).fetchone()
    if row is None:
        return status, output

    replay_mod.checkpoint(conn, trace_id, "pending_approval", {
        "span_id": row["span_id"],
        "tool": row["tool"],
        # Carried: the fingerprint covers where it would run.
        "ns": row["ns"] or "",
        "cwd": row["cwd"] or "",
        # The digest shown is the one the resumed call must match.
        "input_digest": row["input_digest"] or "",
        # The fingerprint for the resume; empty before migration 050 (the digest is compared then).
        "input_sha256": row["input_sha256"] or "",
        "approval_id": int(row["id"]),
    })
    paused = pause_sentence(str(row["tool"] or "this tool"))
    return "needs_approval", f"{output.strip()}\n\n{paused}" if output.strip() else paused
