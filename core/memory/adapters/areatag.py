"""Tag old day and person lines with their area: a one-time backfill, run at start until none is left.

A line said in a space's chat now names its area, which shuts it with a sealed area; older lines do not.
This places each from the conversation its source names, or the access log's write row for the model's
own writes. Best effort: a line with neither trail stays. A conversation's space is read as filed now.
"""

from __future__ import annotations

import re
import sqlite3
import uuid

from core.memory.adapters import folder
from core.memory.adapters import safe_write as sw
from core.memory.app import spacescope
from core.memory.domain import claimedit

__all__ = ["backfill"]

#: The conversation a source names, by the first 8 characters of its id (`core.api.v1.claims._CHAT`).
_CHAT = re.compile(r"(?:extracted from conversation|\bchat) (?P<short>[0-9A-Za-z-]{8})\b")
_ACTOR = "backfill"


def _space(filed: dict[str, str] | None, session: object, row: object) -> str:
    """A conversation's space: the console's record's when it has one (a sealed chat the agent moved out of its space is still its space's), else the row's."""
    return filed.get(str(session), "") if filed is not None else str(row or "")


def _spaces_by_prefix(conn: sqlite3.Connection, filed: dict[str, str] | None) -> dict[str, str]:
    """`{conversation id prefix: space}` for prefixes naming exactly one conversation in a space; one read."""
    seen: dict[str, list[str]] = {}
    for sid, space in conn.execute("SELECT id, space FROM sessions"):
        seen.setdefault(str(sid)[:8], []).append(_space(filed, sid, space))
    return {short: spaces[0] for short, spaces in seen.items() if len(spaces) == 1 and spaces[0]}


def _spaces_by_writer(conn: sqlite3.Connection, filed: dict[str, str] | None) -> dict[str, str]:
    """`{claim id: space}` from the newest access-log write of each claim; one grouped read."""
    rows = conn.execute("SELECT a.claim_id, s.id, s.space FROM memory_access a JOIN runs r ON r.trace_id = a.run JOIN sessions s ON s.id = r.conversation_id "
                        "WHERE a.kind = 'write' AND a.claim_id != '' ORDER BY a.ts, a.id")
    newest = {str(claim_id): _space(filed, sid, space) for claim_id, sid, space in rows}
    return {claim_id: space for claim_id, space in newest.items() if space}


def backfill(conn: sqlite3.Connection) -> int:
    """Tag every untagged live day or person line that a trail places in a space with an area; the number tagged. Never raises past a database or a note it cannot read: what is not done now is done at the next start."""
    try:
        # A space that only names another's sealed area tags nothing into it (`spacescope.routes_into`), here as at the write.
        area_of_space = {item.space: item.area.casefold() for item in spacescope.space_areas(conn) if spacescope.routes_into(conn, item.space, item.area)}
        rows = conn.execute("SELECT path, line_no, text, source, claim_id FROM claims WHERE kind IN ('day', 'person') AND area = '' AND struck = 0 ORDER BY path, line_no").fetchall()
        if not rows or not area_of_space:
            return 0
        filed = spacescope.spaces_filed()                    # a record that does not read tags nothing now: the next start tries again
        by_prefix, by_writer = _spaces_by_prefix(conn, filed), _spaces_by_writer(conn, filed)
    except sqlite3.Error:
        return 0
    wanted: dict[str, dict[int, tuple[str, str]]] = {}
    for path, line_no, text, source, claim_id in rows:
        found = _CHAT.search(source or "")
        space = (by_prefix.get(found.group("short")) if found else None) or by_writer.get(claim_id)
        if space and space in area_of_space:
            wanted.setdefault(path, {})[int(line_no)] = (area_of_space[space], text)
    return sum(_tag(conn, path, lines) for path, lines in wanted.items())


def _tag(conn: sqlite3.Connection, path: str, lines: dict[int, tuple[str, str]]) -> int:
    """One note's lines rewritten in one safe write; 0 when the note moved (retried next start).

    A line is tagged only if it still holds the indexed text, since the index may lag."""
    try:
        expected, block, body = sw.read_for_write(path)
        text = block + body
        rows = text.split("\n")
        held = {c.line_no: c for c in folder.claims(path, text) if not c.struck}
        changed = 0
        for line_no, (area, said) in lines.items():
            claim = held.get(line_no)
            if claim is None or claim.text != said or not 1 <= line_no <= len(rows):
                continue
            tagged = claimedit.area_source(claim.source, area)
            if tagged != claim.source and (cut := rows[line_no - 1].rfind(" — ")) >= 0:
                rows[line_no - 1] = f"{rows[line_no - 1][:cut + 3]}{tagged}"
                changed += 1
        if changed:
            folder.write(conn, path, "\n".join(rows), actor=_ACTOR, trace_id=f"area-tag-{uuid.uuid4().hex[:12]}", expected_sha256=expected)
        return changed
    except (sw.SafeWriteError, OSError, sqlite3.Error):
        return 0
