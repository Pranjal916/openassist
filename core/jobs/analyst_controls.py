"""The analyst's weekly negative controls: plant two faults in a copy of the day's rows, count what it flags.

Runs as `job:analyst-controls` (scope `analyst-controls-read`, no outbound). Only a fault of known shape
tells a clean day from a broken analyst, so it reads the day as `analyst.gather` does, plants a chain break
and an unknown principal in a deep COPY, runs Phase A (and B with an `asker`), and stores one
`analyst_controls` row (113). Real logs and findings are never written; nothing is paged.

A fault is caught only by a finding of its rule naming its own planted row, so a real critical cannot make
a broken rule look healthy. `rules` is the seam a test uses to break one.
"""

from __future__ import annotations

import copy
import json
import sqlite3
from collections.abc import Callable

from core.jobs import analyst, analyst_b, analyst_config, analyst_rules
from core.security import rails as rails_mod
from core.types import now_ms as clock_ms

__all__ = ["SEEDS", "plant", "run"]

#: The rule each planted fault must raise, in the order the card lists them.
SEEDS = ("chain-break", "unknown-principal")
_CHAIN_BREAK = "control-seed.jsonl:1 planted by the weekly controls"


def plant(day: analyst_rules.Day) -> dict[str, str]:
    """Plant the two faults in `day` (a copy) and return the evidence id each must be found under."""
    first = day.since_ms + 1
    row = {"ts_ms": first, "trace_id": "control-seed", "span_id": "control-seed", "ns": "memory",
           "tool": "memory_read", "decision": "allow", "rule": "allowed"}
    ids = {"chain-break": "audit-chain:control-seed.jsonl:1", "unknown-principal": "decisions:control:1"}
    day.audit_breaks.append(_CHAIN_BREAK)
    day.decisions.append({**row, "id": ids["unknown-principal"], "principal": "svc:control-seed"})
    return ids


def run(conn: sqlite3.Connection, trace_id: str, *, clock: Callable[[], int] = clock_ms,
        read: Callable | None = None, verify: Callable | None = None, vault: Callable | None = None,
        jobs: list | None = None, policy: dict | None = None, connected: frozenset[str] | None = None,
        asker=None, rules: tuple = analyst_rules.RULES) -> str:
    """One controls run: stores its `analyst_controls` row and returns the sentence for the job history."""
    from core.jobs.scheduler import schedule as schedule_mod                       # noqa: PLC0415

    began = clock()
    doc = rails_mod.effective()[0] if policy is None else policy
    knobs = analyst_config.load(doc)
    jobs = schedule_mod.load_jobs() if jobs is None else jobs
    live = {j.name for j in schedule_mod.running_jobs(jobs, connected=connected) if j.enabled}
    day = copy.deepcopy(analyst.gather(conn, trace_id, now=began, knobs=knobs, policy=doc, jobs=jobs, live=live,
                                       read=read, verify=verify, vault=vault))
    ids = plant(day)
    found = analyst_rules.apply(day, rules)
    found += analyst_b.find(analyst_b.digests(day, conn, knobs), found, asker, rows_max=knobs.model_rows_max).kept
    missed = [rule for rule in SEEDS if not any(f.rule == rule and ids[rule] in f.evidence for f in found)]
    caught = len(SEEDS) - len(missed)
    with conn:
        conn.execute("INSERT INTO analyst_controls (trace_id, run_ms, seeded, caught, total, missed, duration_ms) "
                     "VALUES (?, ?, ?, ?, ?, ?, ?)",
                     (trace_id, began, len(ids), caught, len(SEEDS), json.dumps(missed), max(0, clock() - began)))
    return (f"controls: {caught} of {len(SEEDS)} planted faults caught"
            + (f"; missed {', '.join(missed)}" if missed else ""))
