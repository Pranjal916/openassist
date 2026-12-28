"""The nightly topics job: the conversations in no topic yet are sorted under names (`core.topics`), by the model on the class the owner set for
jobs. It writes `topics` and `session_topics` and nothing else, and asks nothing about a conversation already filed."""

from __future__ import annotations

import sqlite3
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from core.db import migrate as migrations
from core.jobs import asker as asker_mod
from core.topics.adapters.store import SqliteTopics
from core.topics.app import sort
from core.topics.domain import sorting
from core.topics.domain.sorting import Group, Item

__all__ = ["sort_tonight"]


class ModelGrouper:
    """`core.topics.ports.Grouper`: the sorting asked for in one `asker.JsonAsk` call booked as `topics`, read closed by `sorting.read`."""

    def __init__(self, client: Any, model: str | None, *, conn: sqlite3.Connection, trace_id: str) -> None:
        self._ask = asker_mod.JsonAsk(client, model, conn=conn, trace_id=trace_id, purpose="topics", nothing="nothing sorted",
                                      temperature=0.0, max_tokens=1500, timeout_s=90.0)

    @property
    def answered(self) -> bool:
        """Whether the last ask reached the model (`ports.Grouper`): one that did not is not asked again tonight."""
        return self._ask.answered

    def group(self, items: Sequence[Item], names: Sequence[str]) -> tuple[tuple[Group, ...], str]:
        parsed, says = self._ask(*sorting.brief(items, names))
        if parsed is None:
            return (), says
        groups = sorting.read(parsed, {i.session_id for i in items[:sorting.MAX_SORTED]})
        return (groups, "") if groups else ((), "nothing sorted: the model's answer named no conversation it was shown")

def _file_of(conn: sqlite3.Connection) -> Path:
    """The database file `conn` is open on: the store opens and closes connections of its own, and must not close the daemon's."""
    return Path(str(conn.execute("PRAGMA database_list").fetchone()[2]))


def sort_tonight(conn: sqlite3.Connection, trace_id: str) -> tuple[sort.Sorted, bool]:
    """Tonight's sorting and whether it was refused for want of a model (the run is then blocked, not failed). A night with nothing unsorted asks
    nothing and finds no fault with a missing model."""
    path = _file_of(conn)
    topics = SqliteTopics(lambda: migrations.connect(path))
    if not topics.unsorted(1):
        return sort.run(topics, None), False
    found, why_not = asker_mod.client_for_run(conn)
    grouper = ModelGrouper(found[0], found[1], conn=conn, trace_id=trace_id) if found else None
    return sort.run(topics, grouper, why_not), found is None
