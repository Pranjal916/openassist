"""The nightly security reader: yesterday's sentinel decisions, read as its own principal, one note.

Runs as `job:security-reader` (scope `audit-read`, `jobs.security-reader.reads`) through
`core.security.audit_read`, which asks the sentinel first. No model: the note is counts.

SECURITY: the note carries no text a caller chose. It is searchable memory a later turn may read, so a
tool name or rule id that is not a plain identifier is counted under `other` and never written.
"""

from __future__ import annotations

import re
import sqlite3
from collections import Counter
from collections.abc import Callable
from datetime import datetime, timedelta, timezone

from core.memory.factory import service as memory_service
from core.security import audit_read as audit_read_mod

__all__ = ["JOB", "STREAM", "NOTE_DIR", "day_to_read", "render", "read_day"]

JOB = "security-reader"
STREAM = "decisions"
NOTE_DIR = "security"
_NAME = re.compile(r"[A-Za-z0-9_.:-]{1,64}")


def day_to_read(now: datetime | None = None) -> str:
    """Yesterday, UTC: the sentinel's files are one per UTC day, and only that one is complete."""
    return ((now or datetime.now(timezone.utc)) - timedelta(days=1)).strftime("%Y-%m-%d")


def _name(value: object) -> str:
    return value if isinstance(value, str) and _NAME.fullmatch(value) else "other"


def _table(heading: str, counts: Counter) -> list[str]:
    if not counts:
        return []
    return ["", f"## {heading}", *(f"- {name}: {n}" for name, n in
                                   sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))]


def render(day: str, rows: list[dict]) -> str:
    """The note: how many decisions, then what was refused or held, by rule and by tool."""
    by_decision = Counter(_name(r.get("decision")) for r in rows)
    refused = [r for r in rows if r.get("decision") == "deny"]
    held = [r for r in rows if r.get("decision") == "need_approval"]
    traces = {r["trace_id"] for r in rows if r.get("trace_id")}
    lines = [f"# Security reader, {day} (UTC)", "",
             f"{len(rows)} decisions across {len(traces)} runs: {by_decision.get('allow', 0)} allowed, "
             f"{len(refused)} refused, {len(held)} held for approval."]
    lines += _table("Refused, by rule", Counter(_name(r.get("rule")) for r in refused))
    lines += _table("Refused, by tool", Counter(_name(r.get("tool")) for r in refused))
    lines += _table("Held for approval, by tool", Counter(_name(r.get("tool")) for r in held))
    if not rows:
        lines += ["", "The sentinel recorded nothing this day."]
    return "\n".join(lines) + "\n"


def read_day(conn: sqlite3.Connection, trace_id: str, *, day: str | None = None,
             read: Callable | None = None) -> str:
    """Read one day, write `security/<day>.md`, return the run's one sentence. `Refused` propagates:
    a read the sentinel will not allow is the job failing, not a note saying nothing happened."""
    the_day = day or day_to_read()
    got = (read or audit_read_mod.audit_read)(STREAM, the_day, trace_id=trace_id)
    path = f"{NOTE_DIR}/{the_day}.md"
    memory_service(conn).write_note(
        path, render(the_day, got["rows"]), actor=f"job:{JOB}", trace_id=trace_id)
    return f"{len(got['rows'])} decisions on {the_day}, noted in {path}"
