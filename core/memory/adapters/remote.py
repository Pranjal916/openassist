"""The memory door as the room holds it: every read is the door's own, and every change is the console's.

THE ROOM MOUNTS `/memory` READ-ONLY and has no `/memwrite` at all (`docker-compose.yml`, `deploy/uids.table`): a note is written, audited and indexed by the console, in the one place that
holds the folder, the write trail and the database together. The room asks for each change over its hop to the console (`POST /courier/memory`, `core/api/v1/roomdoor_memory.py`), under the turn's
capability, and the console runs the same door the room used to run in process: the namespace policy, the held writes, the `memory_access` row, the audit trail and the index are all
the console's now. What this class adds is the asking.

IT WRAPS A DOOR AND DELEGATES THE REST (`__getattr__`): the digest, the reads, the persona, the recall query and the policy's refusal before a card is drawn are read-only, so they stay here, on the
read-only folder. A door that cannot reach the console answers a tool in a sentence, as any tool does, and writes nothing.

THE SESSION'S POSTURE RIDES THE REQUEST, as the room last heard it from the guard, and so does the card a resumed call runs under (`approval_id`, for the three tools that need one). The console believes neither on
its word: it joins the posture with the sentinel's and verifies the card itself (`core/api/v1/roomdoor_memory.py`).
"""

from __future__ import annotations

import sqlite3
from typing import Any

from core.clients import web as web_client
from core.memory.door import MemoryDoor, Posture, Turn
from core.types import FailedAnswer

__all__ = ["WritesThroughTheConsole"]


#: The tools the console changes only for the owner's card, and so is told which one.
_CARDED = ("memory_edit_head", "delete_note", "move_note")


def _wire(posture: Posture | None) -> dict[str, bool] | None:
    return None if posture is None else {"memory": bool(posture.memory), "internet": bool(posture.internet)}


class WritesThroughTheConsole:
    """A `MemoryDoor` whose four changes (the tools that write) are made by the console."""

    def __init__(self, door: MemoryDoor, conn: sqlite3.Connection | None = None) -> None:
        self._door, self._conn = door, conn

    def __getattr__(self, name: str) -> Any:
        return getattr(self._door, name)

    def memory_write(self, text: Any, person: Any = None, *, turn: Turn, posture: Posture | None) -> str:
        return self._ask("memory_write", {"text": text, "person": person}, turn, posture)

    def memory_edit_head(self, action: Any = None, old_text: Any = None, new_text: Any = None, file: Any = None, *,
                         turn: Turn, posture: Posture | None) -> str:
        return self._ask("memory_edit_head", {"action": action, "old_text": old_text, "new_text": new_text, "file": file}, turn, posture)

    def delete_note(self, path: Any, why: Any = None, *, turn: Turn, posture: Posture | None) -> str:
        return self._ask("delete_note", {"path": path, "why": why}, turn, posture)

    def move_note(self, path: Any, to_path: Any, to_ns: Any = None, why: Any = None, *, turn: Turn, posture: Posture | None) -> str:
        return self._ask("move_note", {"path": path, "to_path": to_path, "to_ns": to_ns, "why": why}, turn, posture)

    def _settled(self) -> None:
        """This room's own writes are committed before the console is asked to write beside them: a transaction held open here would hold the database against the console until its wait ran out."""
        if self._conn is not None and self._conn.in_transaction:
            self._conn.commit()

    def _ask(self, call: str, arguments: dict[str, Any], turn: Turn, posture: Posture | None) -> str:
        self._settled()
        fields: dict[str, Any] = {"arguments": arguments, "id": turn.id, "posture": _wire(posture)}
        if call in _CARDED and turn.approval_id:
            fields["approval_id"] = turn.approval_id
        try:
            got = web_client.memory_call(call, fields)
        except web_client.WebRefused as exc:
            return FailedAnswer(f"Refused: the console would not make that change ({exc}). Nothing was changed.", "not_run")
        except web_client.WebUnavailable:
            return FailedAnswer("The console could not be reached, so nothing was changed. Say it again in a moment.", "not_run")
        answer, reason = str(got.get("answer") or ""), got.get("reason")
        return FailedAnswer(answer, str(reason)) if reason else answer
