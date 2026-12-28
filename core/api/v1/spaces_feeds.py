"""The data feeds of a space's blocks (`core.spaces.domain.manifest.Feed`): the owner's chats filed under the space, the claims in its memory area, the tasks they gave it.

These are the console's own tables read at the moment of the request, so they are composed here, in the API layer, and not in `core.spaces`, which reaches no other
feature but through its ports. Each is a few rows the block kit draws (`frontend/src/kernel/ui/SpaceBlock.tsx`): a `to` on a row is an app path the row opens, and only a
feed's rows carry one (a watch rule's result is a stranger's and never makes a link). A table that cannot be read is `Fed(None, <sentence>)`, never an empty list that
reads as "nothing here".
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Callable
from typing import Any

from core.views import reads
from core.memory import ports as memory_types
from core.memory.factory import service as memory_service
from core.sessions import store as sessions_mod
from core.spaces.domain.manifest import Feed, Space
from core.spaces.ports import Fed
from core.types import now_ms

__all__ = ["ConsoleFeeds"]

#: How many rows a feed shows. The page names how many there are beyond them.
SHOWN = 5
#: A claim is cut here: a block is a glance, and the Memory tab holds the whole.
CLAIM_CHARS = 160
#: What a task's last run said, cut the same way: the first paragraph of its output.
SAID_CHARS = 160
#: How a run ended that the Tasks page counts as a failure (`surfaces/tasks/words.ts` BAD).
BAD = frozenset({"failed", "error", "dead", "refused", "budget_exceeded", "timeout"})


class ConsoleFeeds:
    """`core.spaces.ports.Feeds` over the console's database. `connect` opens it read-only for the request."""

    def __init__(self, connect: Callable[[], sqlite3.Connection], clock: Callable[[], int] = now_ms) -> None:
        self._connect, self._clock = connect, clock

    def read(self, space: Space, feed: Feed) -> Fed:
        try:
            with contextlib.closing(self._connect()) as conn:
                if feed is Feed.CHATS:
                    return self._chats(conn, space)
                if feed is Feed.MEMORY:
                    return self._memory(conn, space)
                if feed is Feed.TASKS:
                    return self._tasks(conn, space)
        except Exception as exc:                                                            # noqa: BLE001
            return Fed(None, f"The {feed.value} of this space could not be read ({type(exc).__name__}).", "", self._clock())
        return Fed(None, f"{feed.value} is not a feed of rows.", "", self._clock())

    def _chats(self, conn: sqlite3.Connection, space: Space) -> Fed:
        found = sessions_mod.listing(conn, limit=500, spoken_in_only=True, overhead=False, space=space.name)
        rows = [{"title": s.title or "untitled", "when": s.updated_ms, "to": f"/chat/{s.id}"} for s in found[:SHOWN]]
        note = "" if not found else f"{len(found):,}{'+' if len(found) >= 500 else ''} {'chat' if len(found) == 1 else 'chats'} filed here"
        return Fed({"chats": rows}, "", note, self._clock())

    def _memory(self, conn: sqlite3.Connection, space: Space) -> Fed:
        memory = memory_service(conn)
        page = memory.list_claims(f"area:{space.area}", "", None, SHOWN, None)
        total = memory.claim_totals(memory_types.Scope((space.area,))).claims
        rows = [{"text": c.text if len(c.text) <= CLAIM_CHARS else f"{c.text[:CLAIM_CHARS - 1]}…", "day": c.day or ""} for c in page.claims]
        note = "" if not total else f"{total:,} {'claim' if total == 1 else 'claims'} in the {space.area} area"
        return Fed({"claims": rows}, "", note, self._clock())

    def _tasks(self, conn: sqlite3.Connection, space: Space) -> Fed:
        jobs: list[dict[str, Any]] = [j for j in reads.schedule_dict(conn).get("jobs", []) if j.get("authored") and j.get("space") == space.name]
        rows = []
        for job in jobs[:SHOWN]:
            state = ("Off" if not job.get("enabled") else "Last run failed" if job.get("last_status") in BAD
                     else "Last run did not finish" if job.get("last_status") == "unfinished" else "On")
            name = str(job.get("name") or "")
            words = name.replace("_", " ").strip() or name
            rows.append({"name": words[:1].upper() + words[1:], "state": state, "when": str(job.get("when") or ""), "last_said": self._said(conn, job),
                         "to": f"/tasks/{name}"})
        note = "" if not jobs else f"{len(jobs)} {'task' if len(jobs) == 1 else 'tasks'} run from here"
        return Fed({"tasks": rows}, "", note, self._clock())

    @staticmethod
    def _said(conn: sqlite3.Connection, job: dict[str, Any]) -> str:
        """The first paragraph of what the task's newest run said, for a run that ended well and nothing otherwise: a failure's words are the Tasks page's to tell, and a block
        that drew them would read them as the task's answer."""
        trace = job.get("last_trace_id")
        if not trace or job.get("last_status") in BAD or job.get("last_status") == "unfinished":
            return ""
        row = reads.stored_run(conn, trace)      # (trace_id, status, output); this connection has no row factory
        first = (row[2] or "").strip().split("\n\n", 1)[0].strip() if row else ""
        return first if len(first) <= SAID_CHARS else f"{first[:SAID_CHARS - 1]}…"
