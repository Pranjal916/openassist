"""Run listings and the per-run tree, with costs rolled up and events nested.

Split out of the flat `core/views/reads.py` —
one module per read subject, bodies moved verbatim. The package `__init__` re-exports
every public name, so all nine consumers kept their `core.views.reads` spelling. The module
docstring's rule is unchanged and worth restating: nothing in this package opens a
transaction or mutates a row.
"""

from __future__ import annotations

import json
import sqlite3

from core.cost import pricestate
from core.views.reads import parked as parked_mod
from core.runs import record as looprecord
from core.runs import refusal as refusal_mod
from core.util import stayed as stayed_mod
from core.runs.states import run_state
from core.jobs.scheduler import schedule as schedule_mod
from core.security import metered as metered_mod
from core.security.gateway_client import TASK_LEG_PREFIX


_RUN_COLUMNS = (
    "trace_id, task, raw_prompt, ns, tier, adapter, model, started_ts, ended_ts, status, "
    "cap_max_tokens, cap_max_tool_calls, cap_max_wall_s, output, compiled_spec, route, "
    # Eight columns that existed in the table and could not be reached through the
    # API, so the UI could not show *why* a run happened — the difference between "you
    # asked for this" and "it happened while you were asleep" was in the database the
    # whole time and stopped at this string.
    "job, source, conversation_id, memory_used, resumed_count, constrained, session_id, "
    "policy_version"
)


def _json_or_none(value):
    if not value:
        return None
    try:
        return json.loads(value)
    except (json.JSONDecodeError, TypeError):
        return None


#: How much of a memory item's claim titles its row before it is cut — long enough to read
#: as a sentence, short enough that a list of them is still a list.
_MEMORY_TITLE_CUT = 80


def _memory_title(claim: str, path: str) -> str:
    """A memory row's own title: the claim's words, cut to `_MEMORY_TITLE_CUT` — or the
    path, for an item with no claim text (`MEMORY.md`'s own head, which is a head cut and
    not one claim)."""
    claim = claim.strip()
    if not claim:
        return path
    return claim if len(claim) <= _MEMORY_TITLE_CUT else f"{claim[:_MEMORY_TITLE_CUT - 1]}…"


def list_runs(conn: sqlite3.Connection, limit: int = 50, ns: str | None = None,
              state: str | None = None, job: str | None = None) -> list[dict]:
    """Recent runs with their rolled-up cost, newest first.

    The roll-up is a correlated subquery rather than a GROUP BY join so that a run
    with zero events (refused before it started, which is exactly the case the guard
    creates) still appears. A refusal that vanishes from the dashboard would defeat
    the point of auditing refusals.

    `state` filters by the grouped word rather than by a raw status, and the filtering is
    done HERE rather than in the browser — a client-side filter over `limit` rows shows you
    the waiting runs among the most recent sixty, which is a different question from the one
    a person asked and is wrong exactly when the list is long enough to need filtering.
    """
    where, params = "", []
    if ns:
        where = "WHERE r.ns = ?"
        params.append(ns)
    if job:
        # One job's runs: what a task's page and Today's card for it read, newest first.
        where = f"{where} AND r.job = ?" if where else "WHERE r.job = ?"
        params.append(job)
    if state:
        # Expressed as a status list rather than a SQL CASE, so `run_state` stays the ONE
        # definition of the mapping: a second one in SQL would drift the first time a status
        # is added, and it would drift silently because both would still return rows.
        matching = [row["status"] for row in conn.execute(
            "SELECT DISTINCT status FROM runs").fetchall()
            if run_state(row["status"]) == state]
        clause = ("r.status IN (" + ",".join("?" * len(matching)) + ")") if matching else "0"
        where = f"{where} AND {clause}" if where else f"WHERE {clause}"
        params.extend(matching)
    rows = conn.execute(
        f"""
        SELECT {', '.join('r.' + c.strip() for c in _RUN_COLUMNS.split(','))},
          (SELECT COUNT(*) FROM events e WHERE e.trace_id = r.trace_id) AS events,
          -- ONE COST COLUMN (migration 074). It was two subqueries over
          -- two columns whose ratio was the efficiency multiplier; there is one lane and
          -- one number now.
          (SELECT COALESCE(SUM(cost), 0.0) FROM events e WHERE e.trace_id = r.trace_id)
              AS cost,
          (SELECT COALESCE(SUM(tokens_in + cache_read + cache_write), 0)
             FROM events e WHERE e.trace_id = r.trace_id) AS total_input,
          (SELECT COALESCE(SUM(cache_read), 0) FROM events e WHERE e.trace_id = r.trace_id)
              AS cache_read
        FROM runs r {where}
        ORDER BY r.started_ts DESC LIMIT ?
        """,
        (*params, limit),
    ).fetchall()

    out = []
    # WHERE EACH RUN'S CALLS RAN, as they recorded it (`core/util/stayed.py`): True when every call stayed, False when one left, None until a call says. Never `adapter`.
    marks = ",".join("?" * len(rows))
    stayed = {r["trace_id"]: stayed_mod.stayed(r) for r in conn.execute(
        f"SELECT e.trace_id, {stayed_mod.COLUMNS} FROM events e WHERE e.trace_id IN ({marks}) GROUP BY e.trace_id",
        [r["trace_id"] for r in rows])}
    # WHAT THE `cost` BESIDE IT MAY SAY (`core/cost/pricestate.py`), over the same rows it sums: a run whose calls left for an endpoint declared free of charge
    # recorded $0 and reads "not priced", never $0, and one that stayed here reads "local".
    priced = pricestate.read(conn, f"e.trace_id IN ({marks})", [r["trace_id"] for r in rows], key="e.trace_id")
    waiting = parked_mod.open_counts()               # per run, from the sentinel's files: a list shows how many steps wait, never a column's claim
    # WHY A REFUSED RUN WAS REFUSED, as facts (`core/runs/refusal.py`): a task's card on Today links to the plugin whose tools filled the window,
    # as the chat's red card does, instead of quoting the sentence. One statement for the page; a run that wrote none carries no key.
    refused = refusal_mod.read_many(conn, [r["trace_id"] for r in rows if r["status"] == "refused"])
    # HOW THE CLOCK'S OCCURRENCE ENDED, for a run a task made: `unfinished` is an occurrence status only (`core/jobs/scheduler/honest.py`), the run itself reads `ok`, and the Runs list
    # would say it ran. Every other status the occurrence has is the run's own, so only that word is carried, under `occurrence`.
    occurrence = {r["trace_id"]: r["status"] for r in conn.execute(
        f"SELECT trace_id, status FROM job_runs WHERE status = 'unfinished' AND trace_id IN ({marks})", [r["trace_id"] for r in rows])}
    for row in rows:
        run = dict(row)
        run["local"] = stayed.get(run["trace_id"])
        run["price"] = priced[run["trace_id"]]["price"] if run["trace_id"] in priced else "none"
        if run["trace_id"] in occurrence:
            run["occurrence"] = occurrence[run["trace_id"]]
        if run["trace_id"] in refused:
            run["refusal"] = refused[run["trace_id"]]
        run["compiled_spec"] = _json_or_none(run.get("compiled_spec"))
        run["route"] = _json_or_none(run.get("route"))
        run["duration_ms"] = (
            (run["ended_ts"] - run["started_ts"]) if run.get("ended_ts") else None
        )
        run["parked_open"] = waiting.get(run["trace_id"], 0)
        run["output"] = parked_mod.says(conn, run["trace_id"], run.get("status"), run.get("output"), open_count=run["parked_open"])
        out.append(run)
    return out


def _job_still_scheduled(name: str | None) -> bool:
    """Is the automation this run belonged to still on the clock?

    A FUNCTION RATHER THAN TWO LINES INSIDE `run_tree`, and the ratchet asked for it before
    a reader did: `run_tree` sits at the complexity ceiling, so every branch added to it has
    to be paid for. It reads better here anyway — the composer says what it wants, and the
    one place that knows how to answer it is the one that opens the schedule.
    """
    if not name:
        return False
    return any(job.name == name for job in schedule_mod.load_jobs())


def run_tree(conn: sqlite3.Connection, trace_id: str) -> dict | None:
    """One run, with its events nested parent -> child.

    Any span whose `parent_id` is missing from this trace is promoted to a root
    rather than dropped. Losing an event because its parent never arrived (a killed
    process, a partial stream) would make the tree quietly lie about what ran.
    """
    row = conn.execute(
        f"SELECT {_RUN_COLUMNS} FROM runs WHERE trace_id = ?", (trace_id,)
    ).fetchone()
    if row is None:
        return None

    run = dict(row)
    # A BACKGROUND TASK SAYS WHOSE IT IS and the title it was given, so its page reads as that task and leads back to its line in the conversation.
    # A database behind 092 has neither column, and its runs are no task's.
    try:
        lineage = conn.execute("SELECT parent_trace_id, title FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    except sqlite3.OperationalError:
        lineage = None
    run["parent_trace_id"], run["title"] = (lineage["parent_trace_id"], lineage["title"]) if lineage is not None else (None, None)
    run["compiled_spec"] = _json_or_none(run.get("compiled_spec"))
    run["route"] = _json_or_none(run.get("route"))
    run["duration_ms"] = (run["ended_ts"] - run["started_ts"]) if run.get("ended_ts") else None

    # The conversation this run came out of, by NAME. `conversation_id` has always
    # been on the row and rendered as a 32-character hex string, which answers "which
    # chat" with a value no human has ever recognised. One left join makes the answer
    # legible; the id stays on the row for anyone joining on it.
    run["conversation"] = None
    if run.get("conversation_id"):
        found = conn.execute(
            "SELECT id, title FROM sessions WHERE id = ?", (run["conversation_id"],)
        ).fetchone()
        if found is not None:
            run["conversation"] = {"id": found["id"], "title": found["title"] or ""}

    # THE AUTOMATION THIS RUN BELONGED TO, and whether it is still on the clock. `job` has
    # always been on the row, and the run page rendered it as a link to the Tasks LIST —
    # correct about the room and useless about the automation, which is the half of "a run
    # knows which job it was" that was missing.
    #
    # A RUN OUTLIVES THE JOB THAT MADE IT. A pass is retired and its history stays, so the
    # name on this row can be one the schedule no longer carries, and a link to that name is
    # a 404 the screen rendered itself: console errors and an empty page a
    # reader was sent to. The occurrence table already follows the only rule that works here
    # (name it either way, link it only when the destination exists) and could only follow it
    # because the room hands it the schedule; a run page is in another room and cannot ask.
    # So the answer is computed where the row is composed, beside `memory_notes`, which
    # solves exactly this problem for a note that has been deleted since the run.
    run["job_scheduled"] = _job_still_scheduled(run.get("job"))

    # A TASK'S NIGHT, from the sentinel's files and ledger and not from the run's own account (`core/views/reads/parked.py`): how many steps it parked for
    # the owner ("Finished · 1 step parked for you"), and what the sentinel refused it, so a model that says nothing about a refused private read
    # does not hide it. Both empty for any run that is not a task's.
    run["parked"] = parked_mod.run_parks(conn, trace_id, run.get("status"))
    run["output"] = parked_mod.says(conn, trace_id, run.get("status"), run.get("output"), open_count=run["parked"]["open"])
    run["refused"] = (parked_mod.refusals(since_ms=int(run.get("started_ts") or 0) - 60_000, trace_id=trace_id)
                      if trace_id.startswith(TASK_LEG_PREFIX) else parked_mod.refusals(since_ms=2**62))

    # The memory block, as ROWS the UI can render. `memory_used` is the literal JSON
    # string handed to the model — kept verbatim on the row because it is the record of
    # what the run saw. This derives a display companion beside it, built from EACH ITEM
    # ITSELF rather than a read of the notes table: a claim is a line, not a row in
    # `notes`, and the item already carries the line, the claim's own text and its size.
    # `note_id` stays on the shape as `None` — a claim line has no `notes` row to link —
    # so a reader that checks it sees "cannot link this". Any parse failure leaves
    # memory_notes absent: the raw string is still on the row, and a display helper must
    # never take the run detail down with it.
    run["memory_notes"] = None
    if run.get("memory_used"):
        try:
            handed = json.loads(run["memory_used"])
            assert isinstance(handed, list)
            notes = []
            for item in handed:
                if not isinstance(item, dict):
                    continue
                path = str(item.get("path", ""))
                notes.append({
                    "path": path,
                    "line_no": item.get("line_no"),
                    "title": _memory_title(str(item.get("claim") or ""), path),
                    "score": item.get("score"),
                    "reason": item.get("reason"),
                    "note_id": None,
                    # HOW MUCH of the context this item was, off the item's own `bytes` —
                    # the retrieval that built it already measured what it rendered, so this
                    # is the same number the model actually saw rather than a fresh read of
                    # a file that may have moved on since.
                    "bytes": item.get("bytes"),
                })
            run["memory_notes"] = notes
            # The number a reader asks for: not per-note, but what the whole retrieval
            # put in front of the model. `None` when no item could be sized, so the surface
            # can say nothing rather than claim a confident zero.
            sized = [n["bytes"] for n in notes if n["bytes"] is not None]
            run["memory_bytes"] = sum(sized) if sized else None
        except Exception:
            run["memory_notes"] = None

    events = [
        dict(e)
        for e in conn.execute(
            "SELECT * FROM events WHERE trace_id = ? ORDER BY id ASC", (trace_id,)
        ).fetchall()
    ]
    by_span = {e["span_id"]: e for e in events}
    for event in events:
        event["children"] = []
        # WHAT THIS STEP WAS DOING, in the owner's words, on the rows that are the control
        # plane's own thinking rather than the owner's answer. The `purpose` column has carried the
        # fact since migration 051 and this reading passed it through as a bare job name —
        # `intent`, `critic` — beside a model id, which is two pieces of machinery and no
        # sentence. Composed here rather than in the browser for the reason `route_words` and
        # the delta frame's `says` are: the vocabulary lives beside the table it describes.
        event["says"] = metered_mod.says_for(event.get("purpose"))
    # WHAT EACH TOOL GAVE BACK, from its side table (migration 085), on the tool rows where
    # the line above left `says` empty. The same capped string the live frame carried.
    try:
        outputs = dict(conn.execute(
            "SELECT event_id, output FROM tool_outputs WHERE trace_id = ?",
            (trace_id,)).fetchall())
    except sqlite3.Error:
        outputs = {}
    for event in events:
        if event["kind"] == "tool_call" and not event["says"] and event["id"] in outputs:
            event["says"] = outputs[event["id"]]
    # WHAT EACH TOOL WAS ASKED TO DO IT WITH, from its own side table (migration 086, R5) —
    # the arguments, redacted and capped at `looprecord.INPUT_CAP`. `None` on a
    # tool row with no side-table entry: a call made before this migration existed, which
    # this reading must not draw the same as "the call carried nothing" (`parsed_tool_input`
    # returns `{}` for that case, never `None`).
    try:
        inputs = dict(conn.execute(
            "SELECT event_id, input FROM tool_inputs WHERE trace_id = ?",
            (trace_id,)).fetchall())
    except sqlite3.Error:
        inputs = {}
    for event in events:
        event["input"] = (looprecord.parsed_tool_input(inputs[event["id"]])
                          if event["kind"] == "tool_call" and event["id"] in inputs
                          else None)
    roots = []
    for event in events:
        parent = by_span.get(event["parent_id"]) if event["parent_id"] else None
        if parent is None or parent is event:
            roots.append(event)
        else:
            parent["children"].append(event)

    # The reasoning, attached to the turn that produced it. Read as its own query
    # rather than joined into the event rows: it is a different table for a reason (it can
    # be kilobytes per row) and a run that never thought pays one index probe for asking.
    thoughts: dict[str, list[dict]] = {}
    for row in conn.execute(
            "SELECT span_id, seq, ts, text FROM thinking WHERE trace_id = ? "
            "ORDER BY span_id, seq", (trace_id,)).fetchall():
        thoughts.setdefault(row["span_id"], []).append(
            {"seq": row["seq"], "ts": row["ts"], "text": row["text"]})
    for event in events:
        event["thinking"] = thoughts.get(event["span_id"]) or None

    run["tree"] = roots
    run["thinking_blocks"] = sum(len(v) for v in thoughts.values())
    # THE CALLS' OWN WORD on where the run went, beside the row: what each call recorded
    # (`events.on_machine`), never `runs.adapter` (the last answering member's adapter, so a
    # cloud call followed by a local fallback would read as local off the row alone) and never
    # a provider's name. Absent when no call recorded it; the composer then says nothing.
    recorded = stayed_mod.of_events(events)
    if recorded is not None:
        run["calls_local"] = recorded
    run["totals"] = {
        "events": len(events),
        "model_calls": sum(1 for e in events if e["kind"] == "model_call"),
        "tool_calls": sum(1 for e in events if e["kind"] == "tool_call"),
        "cost": sum(e["cost"] or 0.0 for e in events),
        "tokens_in": sum(e["tokens_in"] or 0 for e in events),
        "tokens_out": sum(e["tokens_out"] or 0 for e in events),
        "cache_read": sum(e["cache_read"] or 0 for e in events),
        "cache_write": sum(e["cache_write"] or 0 for e in events),
    }
    return run


def run_status(conn: sqlite3.Connection, trace_id: str) -> str | None:
    """The run's `status`, or None for no such run."""
    row = conn.execute("SELECT status FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    return None if row is None else row["status"]


def stored_run(conn: sqlite3.Connection, trace_id: str) -> sqlite3.Row | None:
    """`trace_id, status, output` of one run, or None."""
    return conn.execute("SELECT trace_id, status, output FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()


def known_traces(conn: sqlite3.Connection, trace_ids: set[str]) -> set[str]:
    """Which of `trace_ids` have a `runs` row, asked 400 at a time."""
    known: set[str] = set()
    for chunk in (sorted(trace_ids)[i:i + 400] for i in range(0, len(trace_ids), 400)):
        marks = ",".join("?" * len(chunk))
        known.update(row[0] for row in conn.execute(f"SELECT trace_id FROM runs WHERE trace_id IN ({marks})", chunk))
    return known


def chat_traces(conn: sqlite3.Connection, session_id: str, limit: int) -> list[str]:
    """The newest `limit` turns of a conversation, newest first: its own runs, not a reader fork's or a task's."""
    return [row["trace_id"] for row in conn.execute(
        "SELECT trace_id FROM runs WHERE conversation_id = ? AND parent_trace_id IS NULL "
        "ORDER BY started_ts DESC, rowid DESC LIMIT ?", (session_id, limit))]
