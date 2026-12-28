"""The sources of one run: the tool results its answer may cite as `[n]`, numbered by the loop.

`GET /runs/{trace_id}/sources` is the only place a number becomes a thing a screen can open. The loop handed the model
`[Source n]` on the first line of each result that worked and stored `n` on that call's `tool_outputs` row when it wrote it
(`core/agent/citations.py`, migration 123); this reads those stored numbers back, joined to the call by its event row. Nothing
is counted again here, and nothing a tool said is read for a number: an `[n]` in an answer with no row stays text on screen.

`plugin` and `tool` are the call's name split at `mcp__<plugin>__<tool>` (a local tool has no plugin), `about` is the one-line
summary the trace already shows, and `says` is what the call returned, cut at `SAYS_CAP` characters with `truncated` set when it
was. All of it is untrusted text for a screen to draw as text. A run from before migration 123 has no sources. A pure read, like
everything in this package.
"""

from __future__ import annotations

import sqlite3

__all__ = ["SAYS_CAP", "sources_of"]

#: How much of a result one source carries; the whole of it is in the run's trace.
SAYS_CAP = 4000


def _split(tool: str | None) -> tuple[str | None, str]:
    """`(plugin, tool)` of a wire name: `mcp__google-workspace__get_message` is `("google-workspace",
    "get_message")`, and a tool the loop owns has no plugin."""
    name = tool or ""
    if name.startswith("mcp__"):
        plugin, _, short = name.removeprefix("mcp__").partition("__")
        return (plugin or None), (short or name)
    return None, name


def sources_of(conn: sqlite3.Connection, trace_id: str) -> dict | None:
    """The run's sources in number order, or `None` for a run this store has never seen."""
    if conn.execute("SELECT 1 FROM runs WHERE trace_id = ?", (trace_id,)).fetchone() is None:
        return None
    # JOINED ON THE EVENT ROW, never on the span id: a local server reuses `call_0` across replies (migration 094).
    rows = conn.execute(
        "SELECT o.source AS n, o.output, e.span_id, e.tool, e.input_summary FROM tool_outputs o "
        "JOIN events e ON e.id = o.event_id WHERE o.trace_id = ? AND o.source IS NOT NULL "
        "ORDER BY o.source, o.event_id", (trace_id,)).fetchall()
    sources = []
    for row in rows:
        plugin, tool = _split(row["tool"])
        output = row["output"] or ""
        sources.append({"n": row["n"], "span_id": row["span_id"], "plugin": plugin, "tool": tool,
                        "about": row["input_summary"] or "", "says": output[:SAYS_CAP],
                        "truncated": len(output) > SAYS_CAP})
    return {"trace_id": trace_id, "sources": sources}
