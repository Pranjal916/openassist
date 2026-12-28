"""The analyst's read: its state, its last finished run and that run's findings, from the tables it writes.

Nothing here writes a row. `state` is one of `none` (the analyst has never run), `running` (the scheduler
holds a queued or running occurrence of the job), `done` (the newest run finished) and `failed` (the newest
run did not, or died without finishing: a `running` run row with no live occurrence is a death, not a run in
progress). Findings are always those of the newest run that finished, so a failed night leaves the last good
answer on screen beside the failure. A field no run carries is `None`.
"""

from __future__ import annotations

import json
import sqlite3

__all__ = ["JOB", "TIERS", "analyst_dict", "status_dict"]

JOB = "analyst"
#: The tiers in the order a screen lists them. A model finding keeps its tier and is marked by `source = 'B'`,
#: counted as `model_only` and not in its tier (110's `model-only` CHECK value is dead: nothing writes it).
TIERS = ("critical", "warning", "note")


def _run(row: sqlite3.Row | None) -> dict | None:
    if row is None:
        return None
    return {"id": row["id"], "started_ms": row["started_ms"], "finished_ms": row["finished_ms"],
            "rows_read": json.loads(row["rows_read"] or "{}"), "pages_sent": row["pages_sent"],
            "error": row["error"], "model": row["model"], "box_kind": row["box_kind"], "phase_b": row["phase_b"],
            "b_kept": row["b_kept"], "b_lowered": row["b_lowered"]}


def _finding(row: sqlite3.Row) -> dict:
    return {"id": row["id"], "rule": row["rule"], "what": row["what"], "evidence": json.loads(row["evidence"]),
            "tier": row["tier"], "suggested_action": row["suggested_action"], "source": row["source"],
            "page": row["page"]}


def analyst_dict(conn: sqlite3.Connection) -> dict:
    """`{state, run, findings, counts, heartbeat_ms}`; `run` is the newest finished run (or the newest
    failed one when none finished) and `error` its reason when it failed."""
    live = conn.execute("SELECT COUNT(*) FROM job_runs WHERE job = ? AND status IN ('queued', 'running')",
                        (JOB,)).fetchone()[0]
    newest = conn.execute("SELECT * FROM analyst_runs ORDER BY id DESC LIMIT 1").fetchone()
    done = conn.execute("SELECT * FROM analyst_runs WHERE state = 'ok' ORDER BY id DESC LIMIT 1").fetchone()
    state = ("running" if live else "none" if newest is None
             else "done" if newest["state"] == "ok" else "failed")
    findings = [] if done is None else [_finding(r) for r in conn.execute(
        "SELECT * FROM analyst_findings WHERE run_id = ? ORDER BY CASE tier WHEN 'critical' THEN 0 "
        "WHEN 'warning' THEN 1 ELSE 2 END, id", (done["id"],))]
    beat = conn.execute("SELECT beat_ms FROM analyst_heartbeat WHERE id = 1").fetchone()
    failure = _run(newest) if state == "failed" else None
    return {"state": state, "run": _run(done), "findings": findings,
            "counts": {**{t: sum(1 for f in findings if f["tier"] == t and f["source"] == "A") for t in TIERS},
                       "model_only": sum(1 for f in findings if f["source"] == "B")},
            "failure": None if failure is None else failure["error"] or "the run did not finish",
            "heartbeat_ms": beat["beat_ms"] if beat else None}


def status_dict(conn: sqlite3.Connection) -> dict:
    """`{run, rows_read, findings, controls, contradicts_a}` for the Agents card, from the tables the analyst writes.

    `run` is the newest finished run with its `duration_ms` (`None` before any), `rows_read` its count per log and
    `findings` its count by tier (`model_only` apart, as `analyst_dict` counts). `controls` is the newest weekly
    controls row: `state` is `none` before a run, `passing` when every planted fault was caught and `failing` when
    one was missed, `missed` naming the rules. `contradicts_a` is the share of the model's findings across every
    run that lowered a Phase-A tier (dropped, counted in `b_lowered`) of those it kept or dropped: `None` before
    the model has answered once."""
    done = conn.execute("SELECT * FROM analyst_runs WHERE state = 'ok' ORDER BY id DESC LIMIT 1").fetchone()
    run = _run(done)
    tiers = {} if done is None else dict(conn.execute(
        "SELECT CASE WHEN source = 'B' THEN 'model_only' ELSE tier END, COUNT(*) FROM analyst_findings "
        "WHERE run_id = ? GROUP BY 1", (done["id"],)).fetchall())
    ctl = conn.execute("SELECT * FROM analyst_controls ORDER BY id DESC LIMIT 1").fetchone()
    controls = {"state": "none", "when": None, "seeded": 0, "caught": 0, "of": 0, "missed": [], "duration_ms": None}
    if ctl is not None:
        controls = {"state": "passing" if ctl["caught"] == ctl["total"] else "failing", "when": ctl["run_ms"],
                    "seeded": ctl["seeded"], "caught": ctl["caught"], "of": ctl["total"],
                    "missed": json.loads(ctl["missed"]), "duration_ms": ctl["duration_ms"]}
    kept, lowered = conn.execute("SELECT COALESCE(SUM(b_kept), 0), COALESCE(SUM(b_lowered), 0) FROM analyst_runs "
                                 "WHERE state = 'ok' AND phase_b = 'ok'").fetchone()
    return {"run": None if run is None else {**run, "duration_ms": (run["finished_ms"] or 0) - run["started_ms"]},
            "rows_read": {} if run is None else run["rows_read"],
            "findings": {t: tiers.get(t, 0) for t in (*TIERS, "model_only")}, "controls": controls,
            "contradicts_a": lowered / (kept + lowered) if kept + lowered else None}
