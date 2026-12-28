"""The room's changes to memory, made by the door.

THE ROOM MOUNTS `/memory` READ-ONLY and has no `/memwrite` (`docker-compose.yml`): a note is written, audited and indexed here, where the folder, the write trail and the database are held together,
and a compromised room can no longer rewrite a note by writing its file. The room asks for each change it used to make in process (`core/memory/adapters/remote.py`): the four memory tools that write
under the capability of the turn it is working for.

THE DOOR RUNS THE SAME CODE THE ROOM RAN: `wiring.door_for`, over this process's own connection, so the namespace policy, the writes held for the owner, the secret filter, the `memory_access` row, the
audit trail with its retained diff and the index are all done here. What the room may say is named below, and nothing else is read: the run is the capability's and is never taken from the body, and
the file the write lands in is the door's choice.

NOTHING THE ROOM SAYS ABOUT ITS AUTHORITY IS BELIEVED. `memory_edit_head`, `delete_note` and `move_note` run only with the owner's card (`core.security.card_for_call`): the row it names is checked
here, with the key the room never holds, against this run, this call, this tool and these arguments, and spent before the change is made; anything else is a 403 `no_card`. The session's posture is the
room's word joined with the sentinel's own for the capability's trace (`gateway_client.read_posture`, a route only the console may call; for a memory write it is given the words, so `derived` is the sentinel's reading of them and the room's word on it only adds doubt), and a sentinel that cannot be asked counts as tainted. A change that
lands asks for the private marks to be rebuilt, off this thread, so a fact saved mid-session is guarded within seconds. A room that skips the card can still ask: it cannot make a change the owner did not tap for, and cannot write a note's bytes, a trail line, a lock or the index.
"""

from __future__ import annotations

import contextlib
import sqlite3
from collections.abc import Mapping
from typing import Any

from fastapi import Body, HTTPException, Request

from core.agent import toolbox
from core.api.v1._base import _writable, courier
from core.jobs import marks as marks_mod
from core.memory import door as door_mod
from core.memory import wiring
from core.security import approvals, card_for_call, gateway_client
from core.security import posture as posture_mod
from core.types import FailedAnswer

__all__ = ["change_memory"]

#: The memory tools that write, by the arguments each declares (`door.TOOLS`).
_TOOLS = {name: door_mod.TOOLS[name] for name in ("memory_write", "memory_edit_head", "delete_note", "move_note")}
_MAY_SAY = frozenset({"call", "arguments", "id", "posture", "approval_id"})
#: The tools that change a whole note or the head: only the owner's card lets them through.
_CARDED = frozenset({"memory_edit_head", "delete_note", "move_note"})
#: Who a card was spent by, on its row.
_SPENT_BY = "courier:memory"


def _bad(status: int, error: str, detail: str) -> HTTPException:
    return HTTPException(status, {"error": error, "detail": detail})


def _spend_the_card(conn: sqlite3.Connection, door: door_mod.MemoryDoor, call: str, body: Mapping[str, Any], said: Mapping[str, Any], trace: str,
                    turn: door_mod.Turn, posture: posture_mod.Posture) -> FailedAnswer | None:
    """The owner's card for this call, spent: `None` when it was and the change may be made, the door's refusal when its own policy bars the change (the card then stays the owner's), and a 403 `no_card` otherwise."""
    if why := card_for_call.refusal(conn, body.get("approval_id"), trace_id=trace, call_id=turn.id, tool=call, arguments=said):
        raise _bad(403, "no_card", why)
    if sentence := door.refusal(call, said, turn=turn, posture=posture):
        return FailedAnswer(sentence, "not_run")
    if not approvals.spend(conn, int(body["approval_id"]), by=_SPENT_BY):
        raise _bad(403, "no_card", "that card has been used")
    return None


@courier.post("/courier/memory")
def change_memory(request: Request, body: dict = Body(default={})) -> dict:
    """Make one change to memory for the turn this call is made under and answer what the tool answered: `{answer, reason}` (`reason` set when it is a refusal or a failure the tool names).
    `memory_edit_head`, `delete_note` and `move_note` also carry the `approval_id` of the owner's card; none that checks out is a 403 `no_card`."""
    if unknown := sorted(set(body) - _MAY_SAY):
        raise _bad(400, "unknown_field", f"the room may not set {', '.join(unknown)}")
    call, arguments = str(body.get("call") or ""), body.get("arguments")
    declared = _TOOLS.get(call)
    if declared is None:
        raise _bad(400, "unknown_call", "the room may ask for memory_write, memory_edit_head, delete_note, move_note")
    if not isinstance(arguments, dict) or (extra := sorted(set(arguments) - set(declared))):
        raise _bad(422, "malformed", f"{call} takes {', '.join(declared)}" + (f", not {', '.join(extra)}" if isinstance(arguments, dict) else ""))
    if call == "memory_write" and door_mod.not_a_string(arguments.get("text")):
        # The sentinel reads the words of a string, and the door used to make text of a list (`str(...)`): a text that is not one is malformed before anything is asked or written.
        raise _bad(422, "malformed", door_mod.TEXT_NOT_A_STRING)
    trace = str(getattr(request.state, "turn_trace", "") or "")
    if not trace:
        raise _bad(422, "no_run", "a change is made for the run the call is made under, and none was named")
    # A memory write's words go with the question: the sentinel's own reading of them (`derived`) is joined with the room's, and a room cannot lower it.
    words = (arguments.get("text") or "") if call == "memory_write" else ""
    posture = posture_mod.joined(posture_mod.parse(body.get("posture")), gateway_client.read_posture(trace, text=words))
    with contextlib.closing(_writable(request)) as conn:
        door = wiring.door_for(conn, toolbox.outside_content)
        turn = door_mod.Turn(run=trace, id=str(body.get("id") or "")[:200])
        said = {name: arguments.get(name) for name in declared}
        refused = _spend_the_card(conn, door, call, body, said, trace, turn, posture) if call in _CARDED else None
        answer = refused if refused is not None else getattr(door, call)(*said.values(), turn=turn, posture=posture)
    if not isinstance(answer, FailedAnswer):
        marks_mod.request_rebuild()
    return {"answer": str(answer), "reason": getattr(answer, "reason", None)}
