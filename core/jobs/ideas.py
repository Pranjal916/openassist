"""The nightly ideas job: suggestions for Today's strip (`core.jobs.goals`), only when Proactivity is Balanced
or Proactive. Writes `ideas` only. The model answers with a place's key from a list: it never writes an
address, and an idea holds no tool, argument or grant."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from core.db import migrate as migrations
from core.jobs.goals.store import SqliteIdeas
from core.jobs.goals import nightly
from core.jobs.goals import ideas as ideas_domain
from core.jobs.goals.ideas import Idea, Place
from core.jobs.goals.titles import GOAL_CHARS, clean
from core.jobs import asker as asker_mod
from core.settings import store as settings_mod
from core.types import now_ms

__all__ = ["file_tonight"]

#: How many of the owner's recent conversations the model sees, and how many installed spaces it may lead to.
RECENT, SPACES = 12, 6


class ModelAsker:
    """`core.jobs.goals.nightly.Asker`: the ideas asked for in one `asker.JsonAsk` call booked as `ideas`, read closed by `ideas.read`."""

    def __init__(self, client: Any, model: str | None, *, conn: sqlite3.Connection, trace_id: str) -> None:
        self._ask = asker_mod.JsonAsk(client, model, conn=conn, trace_id=trace_id, purpose="ideas", nothing="no ideas",
                                      temperature=0.2, max_tokens=600, timeout_s=60.0)

    def ask(self, places: Sequence[Place], recent: Sequence[str], open_titles: Sequence[str]) -> tuple[tuple[Idea, ...], str]:
        parsed, says = self._ask(*ideas_domain.brief(places, recent, open_titles))
        return ((), says) if parsed is None else (ideas_domain.read(parsed, places, open_titles), "")


def _file_of(conn: sqlite3.Connection) -> Path:
    """The database file `conn` is open on: the store opens and closes connections of its own, and must not close the daemon's."""
    return Path(str(conn.execute("PRAGMA database_list").fetchone()[2]))


def _places(conn: sqlite3.Connection) -> tuple[list[Place], list[str]]:
    """The places an idea may lead to, and the titles of the recent conversations among them."""
    chats = conn.execute(
        "SELECT s.id, s.title FROM sessions s WHERE s.archived = 0 AND COALESCE(s.overhead, 0) = 0 AND s.title != '' "
        "AND EXISTS (SELECT 1 FROM messages m WHERE m.session_id = s.id) ORDER BY s.updated_ms DESC, s.id DESC LIMIT ?", (RECENT,)).fetchall()
    spaces = conn.execute("SELECT name FROM spaces ORDER BY name LIMIT ?", (SPACES,)).fetchall()
    titles = [clean(r["title"], GOAL_CHARS) for r in chats]
    places = list(ideas_domain.pages())
    places += [Place(f"chat:{r['id']}", f"/chat/{r['id']}", f"Your conversation: {t}") for r, t in zip(chats, titles, strict=True) if t]
    places += [Place(f"space:{r['name']}", f"/spaces/{r['name']}", f"The {r['name']} space") for r in spaces]
    return places, [t for t in titles if t]


def file_tonight(conn: sqlite3.Connection, trace_id: str) -> tuple[nightly.Filed, bool]:
    """Tonight's ideas and whether they were refused for want of a model (the run is then blocked, not failed). Quiet, a full strip and a
    night with no conversation ask nothing and find no fault with a missing model."""
    path = _file_of(conn)
    store = SqliteIdeas(lambda: migrations.connect(path))
    dial = str(settings_mod.get(conn, "assistant.proactivity"))
    places, recent = _places(conn)
    quiet = dial not in ("balanced", "proactive") or not recent or len(store.open()) >= ideas_domain.MAX_IDEAS
    found, why_not = (None, "") if quiet else asker_mod.client_for_run(conn)
    asker = ModelAsker(found[0], found[1], conn=conn, trace_id=trace_id) if found else None
    done = nightly.run(store, asker, dial=dial, places=places, recent=recent, now_ms=now_ms(), why_not=why_not)
    return done, not quiet and found is None
