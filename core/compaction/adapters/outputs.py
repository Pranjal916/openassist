"""`recall_output(ref, offset, limit)`: a tool output read back from the conversation's own record, in pages.

The record is `tool_outputs`, which the room's sink fills with every output whole, as the model received it but for a secret the sink redacted, before the loop's next step. It
is read by CONVERSATION (the foreground chat's runs, never a subagent's), so any later turn reads what an earlier run of the chat kept; a ref names its run (`<first 8 of the run>:<call id>`, `inline.ref_of`) because a model's
call ids repeat across runs. A bare ref is the asking run's own, then the newest the conversation holds under that id. Another conversation's output, another brain's, and
a row that is gone, all answer with one plain sentence.
"""

from __future__ import annotations

import sqlite3
from typing import Any

from core.compaction.domain import inline
from core.config import fence
from core.types import FailedAnswer

__all__ = ["NAME", "handle", "recorded_output"]

NAME = "recall_output"

#: THE CONVERSATION'S SCOPE IS THE FOREGROUND CHAT'S: a subagent run keeps its parent's `conversation_id` (`092_subagents.sql`), so a row is read by conversation only when its run is
#: no child's (`r.parent_trace_id IS NULL`, which keeps the raw words a reader quarantined from the chat) and the asker is no child's either (which keeps a reader from the chat's outputs).
#: A child reads its own run and nothing else. THE RUN'S OWN ROW FIRST, then the newest. The tool is the span's plugin tool when it has one (a reused ref may name several calls), so a plugin's words are never recalled as a
#: bare string; the brain (`ns`) is part of the ask, as it was when this read one run: another brain's output is not this one's to read.
_FIND = (
    "SELECT o.output, o.trace_id, (SELECT e.tool FROM events e WHERE e.trace_id = o.trace_id AND e.span_id = o.span_id AND e.kind = 'tool_call' AND e.ns = :ns "
    "ORDER BY e.tool LIKE 'mcp\\_\\_%' ESCAPE '\\' DESC, e.id DESC LIMIT 1) AS tool "
    "FROM tool_outputs o LEFT JOIN runs r ON r.trace_id = o.trace_id "
    "WHERE o.span_id = :span AND (o.trace_id = :this OR (:conversation != '' AND r.conversation_id = :conversation AND r.parent_trace_id IS NULL "
    "AND NOT EXISTS (SELECT 1 FROM runs a WHERE a.trace_id = :this AND a.parent_trace_id IS NOT NULL))) "
    "AND (:run = '' OR o.trace_id LIKE :run || '%') "
    "AND EXISTS (SELECT 1 FROM events e WHERE e.trace_id = o.trace_id AND e.span_id = o.span_id AND e.kind = 'tool_call' AND e.ns = :ns) "
    "ORDER BY (o.trace_id = :this) DESC, o.event_id DESC LIMIT 1")


def _number(value: Any, default: int | None) -> int | None:
    """A whole number from what the model sent: a weaker model sends one as text."""
    try:
        return int(str(value).strip())
    except (TypeError, ValueError):
        return default


def _find(conn: sqlite3.Connection | None, *, trace_id: str, ns: str, conversation: str, ref: str) -> tuple[str, str, str] | None:
    """`(output, tool, trace)` of the call `ref` names, or None."""
    if conn is None or not ref:
        return None
    run, span = inline.parse_ref(ref)
    try:
        row = conn.execute(_FIND, {"ns": ns, "span": span, "this": trace_id, "conversation": conversation or "", "run": run}).fetchone()
    except sqlite3.Error:
        return None
    return None if row is None else (str(row[0]), str(row[2] or ""), str(row[1]))


def handle(conn: sqlite3.Connection | None, *, trace_id: str, ns: str, conversation: str, arguments: dict | None) -> str:
    """One page of the output under `ref`, or one plain sentence saying there is none."""
    args = arguments or {}
    ref = str(args.get("ref") or "").strip()
    if not ref:
        return FailedAnswer("recall_output needs a ref — the one a cleared or previewed output names.", "malformed_call")
    found = _find(conn, trace_id=trace_id, ns=ns, conversation=conversation, ref=ref)
    if found is None:
        return f"No output under the ref {ref!r} is kept for this conversation: it belongs to another one, or is no longer kept."
    output, tool, run = found
    body, note = inline.page_parts(output, ref=inline.ref_of(run, inline.parse_ref(ref)[1]), offset=_number(args.get("offset"), 0) or 0, limit=_number(args.get("limit"), None))
    return f"{_as_data(tool, output, body)}\n{note}" if note and body else (_as_data(tool, output, body) or note)


def _as_data(tool: str, stored: str, body: str) -> str:
    """The page as the model first read the result: a plugin's words fenced as data, a built-in's fenced answer (`web_search`, `web_fetch`, `join`) fenced again with what is left of the old
    fence taken off, so a page from the middle has an opening and a closing tag and not a dangling one. WHICH TOOL made the result says whether it was fenced and what the fence names
    (`inline.fence_of`); a tag in the stored text decides nothing. The platform's line is added by the caller, outside the fence.

    A PAGE OF A RECALL ROW IS FENCED WHATEVER IT HOLDS: what a recall returned was a page of a tool's, a file's or a stranger's words, so a page of that is data too. EVERY OTHER PAGE IS ESCAPED as
    its preview was (`inline.shown`): a command's or a file's output is stored as it came, and a tag in it must not open a fence in the model's context."""
    if not body:
        return body
    if tool == NAME:
        return fence.wrap("A page of an earlier recall_output answer.", "recall", NAME, fence.unfence(body), prose=True)
    kind = inline.fence_of(tool)
    if kind is None:
        return fence.escape(body)
    if tool.startswith("mcp__"):
        return fence.plugin_data(tool, body)
    if fence.spans(stored, whole=kind[1]) is None:
        return fence.escape(body)                            # nothing was fenced: an error sentence, or a text that only spells a fence
    return fence.wrap(f"A page of the answer of {tool}.", *kind[0], fence.unfence(body), prose=True)


def recorded_output(conn: sqlite3.Connection | None, *, trace_id: str, ns: str, ref: str) -> str | None:
    """The output this run recorded for its call `ref`, whole and as the trace holds it (a plugin's words raw), or None: what a reader of the trace sees."""
    found = _find(conn, trace_id=trace_id, ns=ns, conversation="", ref=ref)
    return None if found is None else found[0]
