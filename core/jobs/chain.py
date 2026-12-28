"""The scheduled audit-chain check: `verify_chain` on a clock, its result in one row, a break to ntfy.

One writer, one reader: `check()` writes `verify_chain_state`, `state()` reads it, and `GET /api/v1/health`
only calls `state()`. No row means never run (`None`).

The alert never hides the check: the result is recorded before the post, the post's outcome beside it
(`sent`, `unset`, `failed: <why>`), and a failed post is a value, not an exception. A dead-man belongs
to whatever watches the host, reading `checked_ms`, since a stopped scheduler runs nothing.
"""

from __future__ import annotations

import sqlite3
from collections.abc import Callable

from core.jobs.chainstate import record, state
from core.jobs.scheduler.job import InvalidJob
from core.security import audit as audit_mod
from core.security import rails as rails_mod
from core.types import now_ms

__all__ = ["JOB", "check", "state", "cadence_secs", "check_cadence"]

JOB = "verify-chain"
INTERVAL_BOUND = "verify_chain_interval_secs_max"
ALERT_BOUND = "verify_chain_alert_secs_max"
NAME_BOUND = "verify_chain_name_chars_max"      # a break's name as stored and posted
REASON_BOUND = "verify_chain_reason_chars_max"  # a failure's reason in the alert field
#: Calendar facts about the three cadences the scheduler has, not limits.
_SECS = {"day": 86_400, "weekday": 259_200, "week": 604_800}


def cadence_secs(every: str) -> int:
    """The longest gap between two occurrences of a job that runs `every` day, weekday or week."""
    return _SECS.get(every, 0)


def check_cadence(job) -> None:
    """Refuse at load a `verify-chain` schedule slower than the policy's bound
    (`agent.verify_chain_interval_secs_max`), so the host's staleness bound has a meaning."""
    bound = rails_mod.agent_optional_positive_int(INTERVAL_BOUND)
    gap = cadence_secs(job.every)
    if bound is not None and gap > bound:
        raise InvalidJob(f"{job.name}: runs every {job.every} ({gap}s), over the policy's "
                         f"agent.{INTERVAL_BOUND} of {bound}s")


def check(conn: sqlite3.Connection, *, trace_id: str = "", send: Callable | None = None,
          now: int | None = None) -> str:
    """Walk the chain, record the result, alert on a break. Returns the run's one sentence. `trace_id` joins
    the sentinel's audit row; `send` is `ntfy.post`'s seam."""
    from core.jobs import ntfy as ntfy_mod                         # noqa: PLC0415

    cap = rails_mod.agent_required_positive_int(NAME_BOUND)
    breaks = [str(b)[:cap] for b in audit_mod.verify_chain(conn)]
    checked = now_ms() if now is None else now
    record(conn, checked, breaks, "unset")           # the check is on record before any post
    alert = "unset"
    if breaks:
        alert = _alert(conn, breaks, trace_id, send, ntfy_mod)
        record(conn, checked, breaks, alert)
    said = f"{len(breaks)} break(s)" if breaks else "chain intact"
    return f"{said}; alert {alert}" if breaks else said


def _alert(conn, breaks, trace_id, send, ntfy_mod) -> str:
    try:
        where = ntfy_mod.target(conn)
        if where is None:
            return "unset"
        (send or ntfy_mod.post)(
            where[0], where[1], "audit chain broken:\n" + "\n".join(breaks), trace_id=trace_id,
            timeout_s=float(rails_mod.agent_required_positive_int(ALERT_BOUND)))
    except Exception as exc:                                      # noqa: BLE001
        # Total: a missing or malformed cap leaves the reason whole, so the run keeps its breaks.
        try:
            cap = rails_mod.agent_optional_positive_int(REASON_BOUND)
        except rails_mod.PolicyKeyError:
            cap = None
        said = str(exc) if isinstance(exc, ntfy_mod.Refused) else f"{type(exc).__name__}: {exc}"
        return f"failed: {said[:cap]}"
    return "sent"
