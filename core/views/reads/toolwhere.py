"""Where a tool call ran, as the `tool_outputs` row remembers it — one rule for the trace
read and the events list. `isolated` is a bool only when the row holds one (NULL is no claim);
`box` is the box id only when non-empty; `hosts` is the list of hostnames a plugin call's room
could reach, `[]` for a room with no network and absent when the row made no claim."""

from __future__ import annotations

import sqlite3

from core.db.tool_input import parsed_hosts

__all__ = ["ran_where", "where_for_events"]


def ran_where(isolated, box, hosts=None) -> dict:
    out: dict = {}
    if isolated is not None:
        out["isolated"] = bool(isolated)
    if box:
        out["box"] = box
    listed = parsed_hosts(hosts)
    if listed is not None:
        out["hosts"] = listed
    return out


def where_for_events(conn: sqlite3.Connection, events: list[dict]) -> None:
    """Add `isolated` / `box` to the tool-call events of one page, in place, keyed on
    (trace_id, event_id); a call with no `trace_id` is skipped, never fatal."""
    calls = [e for e in events
             if e.get("kind") == "tool_call" and e.get("trace_id") is not None]
    if not calls:
        return
    pairs = [(e["trace_id"], e["id"]) for e in calls]
    rows = conn.execute(*where_query(pairs)).fetchall()
    found = {(r["trace_id"], r["event_id"]): ran_where(r["isolated"], r["box"], r["hosts"]) for r in rows}
    for e in calls:
        e.update(found.get((e["trace_id"], e["id"]), {}))


def where_query(pairs: list[tuple[str, int]]) -> tuple[str, list]:
    marks = ",".join("(?,?)" for _ in pairs)
    params = [value for pair in pairs for value in pair]
    return (f"SELECT trace_id, event_id, isolated, box, hosts FROM tool_outputs "
            f"WHERE (trace_id, event_id) IN (VALUES {marks})", params)
