"""Episodic recall: searching what was said, not what was written down.

`claims` is semantic memory, the facts deliberately written; `messages` (indexed in `messages_fts`) is
the conversation itself, so "what did we say about X" needs no note.

This is a tool result, never pushed into a turn: the model asks through `memory_search`'s
`scope="conversations"` and reads on with `memory_read("conversation:<id8>#<message id>")`. The push
carries only a pointer (`pointer`): days and counts of the owner's own matching messages, never words.

No namespace filter (memory is one folder; `messages.ns` is NULL until an answer lands). No recency
decay: bm25, ties newest first. `day` is the owner's day (`clock.memory_day`).
"""

from __future__ import annotations

import math
import re
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime

from core.memory.adapters import clock
from core.memory.app import spacescope
from core.memory.domain import fate as fate_mod
from core.memory.domain.fts import escape_fts, query_terms
from core.memory.domain.shapes import OUTSIDE_ROLE

__all__ = ["Recall", "Conversation", "Turn", "search", "conversations", "page", "pointer", "find_session",
           "reindex", "forgotten", "FORGOTTEN", "READABLE_ROLES", "OUTSIDE_ROLE", "EXCLUDED_KINDS", "WINDOW", "MORE_HITS", "PAGE_MAX", "TURN_CHARS"]

#: Roles a search may surface. `system` rows are indexed but filtered here: our own scaffolding must not
#: come back dressed as a past conversation.
READABLE_ROLES = ("user", "assistant")

#: Kinds never returned: a `compaction` row is our own paraphrase of turns already indexed.
EXCLUDED_KINDS = ("compaction",)

#: Snippet width, in tokens, for the excerpt FTS5 builds around the match.
EXCERPT_TOKENS = 24
#: Messages shown either side of a conversation's best hit.
WINDOW = 2
#: The most messages one `page` returns, and the most characters of any one message a window or a page shows.
PAGE_MAX = 30
TURN_CHARS = 600
#: How many further hits of one conversation a grouped search shows beside its window.
MORE_HITS = 2
#: How many hits a grouped search ranks before it groups them by conversation.
_POOL = 60
#: The share of the question's terms an owner message must hold to count for the pointer (at least two terms).
POINTER_SHARE = 0.5


@dataclass(frozen=True)
class Recall:
    """One past turn that matched a search."""

    session_id: str
    message_id: int
    role: str
    ts: int
    day: str
    excerpt: str
    #: bm25, so SMALLER IS BETTER — the same number line `core/memory/adapters/index.Hit.score` uses.
    score: float


def _leave_out(exclude_spaces: Sequence[str], exclude_areas: Sequence[str], exclude_sessions: Sequence[str] = ()) -> str:
    """The predicate leaving out sealed spaces' chats, removed spaces' sealed areas' chats, and `exclude_sessions`."""
    out = f" AND COALESCE(sessions.space, '') NOT IN ({', '.join('?' * len(exclude_spaces))})" if exclude_spaces else ""
    if exclude_areas:
        out += f" AND messages.session_id NOT IN (SELECT session_id FROM removed_space_chats WHERE area IN ({', '.join('?' * len(exclude_areas))}))"
    if exclude_sessions:
        out += f" AND messages.session_id NOT IN ({', '.join('?' * len(exclude_sessions))})"
    return out


def _window_clause(since_ms: int | None, until_ms: int | None) -> tuple[str, list[int]]:
    clause, args = "", []
    if since_ms is not None:
        clause, args = clause + " AND messages.created_ms >= ?", [*args, int(since_ms)]
    if until_ms is not None:
        clause, args = clause + " AND messages.created_ms < ?", [*args, int(until_ms)]
    return clause, args


def search(conn: sqlite3.Connection, query: str, *, limit: int = 5, exclude_spaces: Sequence[str] = (), exclude_areas: Sequence[str] = (),
           since_ms: int | None = None, until_ms: int | None = None, roles: Sequence[str] = READABLE_ROLES,
           exclude_session: str = "") -> list[Recall]:
    """Top-k past turns for `query`, most relevant first.

    Excludes overhead sessions and `system` rows; an empty or punctuation-only query returns `[]`.
    `exclude_spaces` and `exclude_areas` leave out sealed spaces' chats (and those of removed spaces), as
    the console's own record files them (`spacescope.sealed_chat_ids`).
    """
    match = escape_fts(query)
    if not match:
        return []
    limit = max(1, limit)
    # The console's own record seals too, even if the agent moved the row; an unreadable record leaves out every conversation.
    try:
        exclude_sessions = tuple(sorted(spacescope.sealed_chat_ids(exclude_spaces, exclude_areas))) if exclude_spaces or exclude_areas else ()
    except sqlite3.Error:
        return []
    leave_out = _leave_out(exclude_spaces, exclude_areas, exclude_sessions)
    within, window_args = _window_clause(since_ms, until_ms)
    leave_out += within + (" AND messages.session_id != ?" if exclude_session else "")
    rows = conn.execute(
        f"""
        SELECT messages.id AS id, messages.session_id AS session_id,
               messages.role AS role, messages.kind AS kind,
               messages.created_ms AS created_ms,
               snippet(messages_fts, 0, '', '', '…', ?) AS excerpt,
               bm25(messages_fts) AS score
          FROM messages_fts
          JOIN messages ON messages.id = messages_fts.rowid
          LEFT JOIN sessions ON sessions.id = messages.session_id
         WHERE messages_fts MATCH ?
           AND messages.role IN ({",".join("?" for _ in roles)})
           AND COALESCE(messages.kind, '') NOT IN ({",".join("?" for _ in EXCLUDED_KINDS)})
           AND COALESCE(sessions.overhead, 0) = 0{leave_out}
         ORDER BY score, messages.created_ms DESC
         LIMIT ?
        """,
        (EXCERPT_TOKENS, match, *roles, *EXCLUDED_KINDS, *exclude_spaces, *exclude_areas, *exclude_sessions, *window_args,
         *([exclude_session] if exclude_session else []), limit),
    ).fetchall()
    # One zone lookup for the whole result set, not one per hit.
    tz = clock.owner_tz()
    return [
        Recall(
            session_id=row["session_id"], message_id=int(row["id"]),
            role=_role(row), ts=int(row["created_ms"]), day=_day(int(row["created_ms"]), tz),
            excerpt=(row["excerpt"] or "").strip(), score=float(row["score"]))
        for row in rows
    ]


def _role(row) -> str:
    """A subagent's report reads as outside text whatever its role column says."""
    return OUTSIDE_ROLE if row["kind"] == "subagent" else row["role"]


def _day(created_ms: int, tz) -> str:
    return clock.memory_day(datetime.fromtimestamp(created_ms / 1000, tz=UTC), days_ago=0, tz=tz)


@dataclass(frozen=True)
class Turn:
    """One message of a past conversation as a window or a page shows it: its words cut at `TURN_CHARS`."""

    message_id: int
    role: str
    day: str
    text: str


@dataclass(frozen=True)
class Conversation:
    """One past conversation a grouped search found: day, title, match count, best hit and its `WINDOW`."""

    session_id: str
    title: str
    day: str
    hits: int
    best: Recall
    window: tuple[Turn, ...]
    #: The next best hits outside the window (at most `MORE_HITS`), so a second match is not lost.
    more: tuple[Turn, ...] = ()


_READABLE_ROW = (f"messages.role IN ({','.join(repr(r) for r in READABLE_ROLES)}) "
                 f"AND COALESCE(messages.kind, '') NOT IN ({','.join(repr(k) for k in EXCLUDED_KINDS)})")


#: What a past turn shows where it said the words of a claim the owner forgot.
FORGOTTEN = "[forgotten]"


def forgotten(conn: sqlite3.Connection) -> re.Pattern[str] | None:
    """The words of each claim the owner forgot that no live claim still says (a move or an unpin leaves one), without case."""
    words = {" ".join(row[0].split()).rstrip(".!? ") for row in conn.execute(
        "SELECT text FROM claims c WHERE struck = 1 AND fate = ? AND NOT EXISTS "
        "(SELECT 1 FROM claims l WHERE l.struck = 0 AND l.text_key = c.text_key)", (fate_mod.GONE,))}
    words = sorted((w for w in words if len(w) >= 3), key=len, reverse=True)
    return re.compile("|".join(map(re.escape, words)), re.IGNORECASE) if words else None


def _turns(rows, tz, hush: re.Pattern[str] | None = None) -> list[Turn]:
    out = []
    for row in rows:
        text = " ".join(str(row["content"] or "").split())
        text = hush.sub(FORGOTTEN, text) if hush else text
        cut = text[:TURN_CHARS] + ("…" if len(text) > TURN_CHARS else "")
        out.append(Turn(message_id=int(row["id"]), role=_role(row), day=_day(int(row["created_ms"]), tz), text=cut))
    return out


def _around(conn: sqlite3.Connection, session_id: str, hit: Recall, tz, hush: re.Pattern[str] | None = None) -> tuple[Turn, ...]:
    """The hit and up to `WINDOW` readable messages either side of it in its conversation, oldest first."""
    cols = "messages.id AS id, messages.role AS role, messages.kind AS kind, messages.content AS content, messages.created_ms AS created_ms"
    before = conn.execute(
        f"SELECT {cols} FROM messages WHERE session_id = ? AND {_READABLE_ROW} "
        "AND (created_ms < ? OR (created_ms = ? AND id < ?)) ORDER BY created_ms DESC, id DESC LIMIT ?",
        (session_id, hit.ts, hit.ts, hit.message_id, WINDOW)).fetchall()
    after = conn.execute(
        f"SELECT {cols} FROM messages WHERE session_id = ? AND {_READABLE_ROW} "
        "AND (created_ms > ? OR (created_ms = ? AND id >= ?)) ORDER BY created_ms, id LIMIT ?",
        (session_id, hit.ts, hit.ts, hit.message_id, WINDOW + 1)).fetchall()
    return tuple(_turns([*reversed(before), *after], tz, hush))


def conversations(conn: sqlite3.Connection, query: str, *, limit: int = 5, exclude_spaces: Sequence[str] = (),
                  exclude_areas: Sequence[str] = (), since_ms: int | None = None,
                  until_ms: int | None = None) -> list[Conversation]:
    """Past conversations matching `query`, ranked by each one's best hit; `since_ms`/`until_ms` bound the messages."""
    hits = search(conn, query, limit=_POOL, exclude_spaces=exclude_spaces, exclude_areas=exclude_areas,
                  since_ms=since_ms, until_ms=until_ms)
    grouped: dict[str, list[Recall]] = {}
    for hit in hits:
        grouped.setdefault(hit.session_id, []).append(hit)
    tz, hush = clock.owner_tz(), forgotten(conn)
    out = []
    for session_id, found in list(grouped.items())[:max(1, limit)]:
        row = conn.execute("SELECT title FROM sessions WHERE id = ?", (session_id,)).fetchone()
        window = _around(conn, session_id, found[0], tz, hush)
        inside = {t.message_id for t in window}
        further = [h.message_id for h in found[1:] if h.message_id not in inside][:MORE_HITS]
        more = tuple(_turns(conn.execute(
            "SELECT id, role, kind, content, created_ms FROM messages WHERE id IN (" + ", ".join("?" * len(further)) + ") ORDER BY created_ms, id",
            further).fetchall(), tz, hush)) if further else ()
        out.append(Conversation(session_id=session_id, title=str((row["title"] if row else "") or ""),
                                day=found[0].day, hits=len(found), best=found[0], window=window, more=more))
    return out


def find_session(conn: sqlite3.Connection, prefix: str) -> str | None:
    """The one conversation whose id starts with `prefix`; None for none, several, or a non-hex prefix."""
    prefix = prefix.strip().lower()
    if len(prefix) < 8 or any(c not in "0123456789abcdef-" for c in prefix):
        return None
    rows = conn.execute("SELECT id FROM sessions WHERE lower(id) LIKE ? || '%' AND COALESCE(overhead, 0) = 0 LIMIT 2",
                        (prefix,)).fetchall()
    return str(rows[0][0]) if len(rows) == 1 else None


def page(conn: sqlite3.Connection, session_id: str, *, start_id: int, count: int) -> tuple[list[Turn], int | None]:
    """Up to `count` (max `PAGE_MAX`) readable messages of one conversation from `start_id`, and the next page's id."""
    count = max(1, min(int(count), PAGE_MAX))
    anchor = conn.execute("SELECT created_ms FROM messages WHERE id = ? AND session_id = ?", (start_id, session_id)).fetchone()
    if anchor is None:
        return [], None
    rows = conn.execute(
        "SELECT messages.id AS id, messages.role AS role, messages.kind AS kind, messages.content AS content, "
        f"messages.created_ms AS created_ms FROM messages WHERE session_id = ? AND {_READABLE_ROW} "
        "AND (created_ms > ? OR (created_ms = ? AND id >= ?)) ORDER BY created_ms, id LIMIT ?",
        (session_id, anchor[0], anchor[0], start_id, count + 1)).fetchall()
    turns = _turns(rows[:count], clock.owner_tz(), forgotten(conn))
    return turns, (int(rows[count]["id"]) if len(rows) > count else None)


def pointer(conn: sqlite3.Connection, query: str, *, exclude_session: str = "", exclude_spaces: Sequence[str] = (),
            exclude_areas: Sequence[str] = (), since_ms: int | None = None, until_ms: int | None = None,
            most: int = 2) -> list[tuple[str, str, int]]:
    """`(session_id, day, matching messages)` for up to `most` conversations, counting only the owner's own
    messages holding `POINTER_SHARE` of the terms; the current conversation is left out. No words returned."""
    terms = [t.casefold() for t in query_terms(query)]
    if not terms:
        return []
    need = max(min(2, len(terms)), math.ceil(len(terms) * POINTER_SHARE))
    hits = search(conn, query, limit=_POOL, exclude_spaces=exclude_spaces, exclude_areas=exclude_areas,
                  since_ms=since_ms, until_ms=until_ms, roles=("user",), exclude_session=exclude_session)
    counted: dict[str, list[Recall]] = {}
    for hit in hits:
        if hit.role != "user":
            continue
        row = conn.execute("SELECT content FROM messages WHERE id = ?", (hit.message_id,)).fetchone()
        said = {w.casefold() for w in query_terms(str(row["content"] if row else ""))}
        if sum(1 for t in terms if any(w == t or (len(t) >= 4 and w.startswith(t[:4])) for w in said)) >= need:
            counted.setdefault(hit.session_id, []).append(hit)
    return [(session_id, found[0].day, len(found)) for session_id, found in list(counted.items())[:most]]


def reindex(conn: sqlite3.Connection) -> int:
    """Rebuild `messages_fts` from `messages` with migration 070's own statement; returns the row count."""
    with conn:
        conn.execute("INSERT INTO messages_fts (messages_fts) VALUES ('rebuild')")
    return int(conn.execute("SELECT COUNT(*) FROM messages").fetchone()[0])
