"""The context block a conversation pins so its later turns are cache reads.

Exact bytes make later turns cache reads, and changing or removing text breaks the prefix, so the block is
fixed once per conversation per brain and replayed verbatim. Imports nothing from `core`.
"""

from __future__ import annotations

import json
import sqlite3

__all__ = ["pinned_context", "pin_context", "unpin_context", "RETIRED_DIGEST"]

#: The opening of a retired newest-claims digest; a pin carrying it is dropped so it is not replayed.
RETIRED_DIGEST = "MEMORY.md has nothing durable saved yet"


def pinned_context(conn: sqlite3.Connection, session_id: str,
                   ns: str | None) -> tuple[str, list[dict]] | None:
    """The `(block, notes)` pinned for this conversation and brain, or None; each note is `{"ns", "path"}`.

    Scoped to `ns`, so another brain's notes never leak; bare-list rows belong to `context_ns`. A block
    carrying `RETIRED_DIGEST` reads as no pin.
    """
    row = conn.execute(
        "SELECT context_block, context_paths, context_ns FROM sessions WHERE id = ?",
        (session_id,)).fetchone()
    if row is None or not row["context_block"]:
        return None
    if (row["context_ns"] or None) != (ns or None):
        return None
    if RETIRED_DIGEST in row["context_block"]:
        unpin_context(conn, session_id)
        return None
    try:
        stored = json.loads(row["context_paths"] or "[]")
    except ValueError:
        stored = []
    return row["context_block"], _pinned_notes(stored, row["context_ns"])


#: Optional claim fields carried beside `{ns, path}`; none invented.
_ITEM_FIELDS = ("line_no", "claim", "bytes", "lineage")


def _pinned_notes(stored: list, context_ns: str | None) -> list[dict]:
    """`context_paths` as `{ns, path, ...}` rows; a bare string is the conversation's own brain."""
    out: list[dict] = []
    for item in stored:
        pair = item if isinstance(item, dict) else {"path": item}
        path = str(pair.get("path") or "")
        if not path:
            continue
        row = {"ns": str(pair.get("ns") or context_ns or ""), "path": path}
        for key in _ITEM_FIELDS:
            if pair.get(key) is not None:
                row[key] = pair[key]
        out.append(row)
    return out


def pin_context(conn: sqlite3.Connection, session_id: str, block: str,
                notes: list[dict], ns: str | None) -> None:
    """Fix this conversation's context block for verbatim replay; overwritten only after a `pinned_context` miss."""
    stored = []
    for n in notes:
        if not isinstance(n, dict) or not n.get("path"):
            continue
        row = {"ns": str(n.get("ns") or ns or ""), "path": str(n.get("path") or "")}
        for key in _ITEM_FIELDS:
            if n.get(key) is not None:
                row[key] = n[key]
        stored.append(row)
    with conn:
        conn.execute(
            "UPDATE sessions SET context_block = ?, context_paths = ?, context_ns = ? WHERE id = ?",
            (block, json.dumps(stored), ns, session_id))


def unpin_context(conn: sqlite3.Connection, session_id: str) -> None:
    """Let go of the pinned block at a summary pass, so the next turn reads and pins afresh."""
    with conn:
        conn.execute("UPDATE sessions SET context_block = NULL, context_paths = NULL, context_ns = NULL WHERE id = ?", (session_id,))
