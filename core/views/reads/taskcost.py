"""What it cost to finish what you asked — per completed TASK, not per token.

THE DENOMINATOR HAD TO BE DEFINED BEFORE THE NUMBER COULD EXIST. Nothing in the schema
is a task: a run is one trace, an occurrence is one row in the job queue, and neither is
what a person means by "a thing that got done". So, said plainly:

* **A finished automation task is one completed occurrence** (`job_runs.status = 'ok'`),
  with EVERY attempt's spend inside it. A retry reopens the same row and starts a fresh
  run, so the join is by job and window — runs of that job that started between the
  occurrence coming due and it finishing — never by the row's `trace_id`, which only ever
  names the LAST attempt. A retried occurrence is one task with two runs' worth of spend,
  not two tasks. THE WINDOW IS A PROXY, said plainly: two occurrences of one job that
  overlap in time (a press beside the tick) can both claim a run that started inside the
  overlap. A run another occurrence names as its own is excluded; a run neither names is
  attributed to every window it fell in. Only a `job_run_id` on `runs` closes that fully.
* **A finished human task is one completed run a person started** (`runs.status = 'ok'`,
  no job, through a door a person uses — the sources in `core.runs.states.HUMAN_SOURCES`). A pause and a resume stay on one trace, so a resumed run is one task.
* **A failed one is not a task.** It cost something and finished nothing; the ledger
  still counts its spend, this does not count it as done.

Local-time days, because "yesterday" is the owner's yesterday and not UTC's.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

from core.runs.states import HUMAN_SOURCES
from core.settings import tz as tz_mod

__all__ = ["completed", "yesterday", "HUMAN_SOURCES"]


def completed(conn: sqlite3.Connection, since_ms: int, until_ms: int) -> dict:
    """Finished tasks inside `[since, until)`, split human / automation, with their spend."""
    marks = ",".join("?" * len(HUMAN_SOURCES))
    human = conn.execute(f"""
        SELECT COUNT(*) AS count,
               COALESCE(SUM(cost), 0.0) AS cost
          FROM (SELECT r.trace_id,
                       COALESCE(SUM(e.cost), 0.0) AS cost
                  FROM runs r LEFT JOIN events e ON e.trace_id = r.trace_id
                       AND COALESCE(e.overhead, 0) = 0  -- control-plane spend is the ledger's, not the task's
                 WHERE r.job IS NULL AND r.status = 'ok'
                   AND COALESCE(r.source, '') IN ({marks})
                   AND COALESCE(r.ended_ts, r.started_ts) >= ?
                   AND COALESCE(r.ended_ts, r.started_ts) < ?
                 GROUP BY r.trace_id)
    """, (*HUMAN_SOURCES, since_ms, until_ms)).fetchone()
    automation = conn.execute("""
        SELECT COUNT(*) AS count,
               COALESCE(SUM(cost), 0.0) AS cost
          FROM (SELECT jr.id,
                       COALESCE(SUM(e.cost), 0.0) AS cost
                  FROM job_runs jr
                  LEFT JOIN runs r ON r.job = jr.job
                       AND r.started_ts >= jr.scheduled_for
                       AND r.started_ts <= jr.finished_ts
                       AND NOT EXISTS (SELECT 1 FROM job_runs o
                                        WHERE o.id != jr.id AND o.trace_id = r.trace_id)
                  LEFT JOIN events e ON e.trace_id = r.trace_id
                       AND COALESCE(e.overhead, 0) = 0  -- control-plane spend is the ledger's, not the task's
                 WHERE jr.status = 'ok' AND jr.finished_ts >= ? AND jr.finished_ts < ?
                 GROUP BY jr.id)
    """, (since_ms, until_ms)).fetchone()
    # ONE FIGURE PER SPLIT. It was once `paid_usd` and `value_usd` — what we
    # paid marginally against what the work was worth at market — and their gap was the
    # efficiency story. One lane, one number: `cost_usd` is what these tasks cost.
    parts = {
        "human": {"count": int(human["count"]),
                  "cost_usd": round(float(human["cost"]), 6)},
        "automation": {"count": int(automation["count"]),
                       "cost_usd": round(float(automation["cost"]), 6)},
    }
    return {
        "count": parts["human"]["count"] + parts["automation"]["count"],
        "cost_usd": round(parts["human"]["cost_usd"] + parts["automation"]["cost_usd"], 6),
        "since_ms": since_ms, "until_ms": until_ms, **parts,
    }


def yesterday(conn: sqlite3.Connection, *, now: datetime | None = None) -> dict:
    """The owner's yesterday, midnight to midnight in the owner's zone (`core.settings.tz`)."""
    zone = tz_mod.owner_zone()
    moment = (now or datetime.now(zone)).astimezone(zone)
    today = moment.replace(hour=0, minute=0, second=0, microsecond=0)
    start = today - timedelta(days=1)
    return completed(conn, int(start.timestamp() * 1000), int(today.timestamp() * 1000))
