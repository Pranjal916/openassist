"""What the loop decides about memory before it asks the door.

Whether a turn searches is the turn intent's; this narrates it, picks the search words, and says which
notes a run could see. The head of `MEMORY.md` rides every turn regardless.
"""

from __future__ import annotations

import re
import sqlite3
from collections.abc import Sequence

from core.agent.context.turnintent import TurnIntent


__all__ = ["refs_of", "wants_notes", "inherited_query"]


def wants_notes(intent: TurnIntent) -> bool:
    """The turn intent's search decision (`core.agent.context.turnintent`), and the one line the run says when it skips."""
    if intent.searches:
        return True
    print("  memory: no search for this turn (MEMORY.md loaded, search still offered)")
    return False


def inherited_query(conn: sqlite3.Connection, session_id: str | None, text: str) -> str:
    """The text a turn's search runs on: a wordless follow-up ("?") reuses the previous question, else `text`."""
    if re.search(r"\w{2,}", text or "") or not session_id:
        return text
    try:
        rows = conn.execute("SELECT content FROM messages WHERE session_id = ? AND role = 'user' "
                            "ORDER BY seq DESC LIMIT 4", (session_id,)).fetchall()
    except sqlite3.Error:
        return text
    return next((r[0] for r in rows if r[0] != text and re.search(r"\w{2,}", r[0] or "")), text)


def refs_of(rows: Sequence[dict]) -> tuple[str, ...]:
    """The folder paths a run could see — what `influenced_by` carries to the gateway."""
    return tuple(str(r["path"]) for r in rows if r.get("path"))
