"""Asking the sentinel for the ticket that starts a plugin's room.

`room_ticket` is the one question a room start asks first (`gateway/internal/server/roomstart.go`). The broker's start path presents
what it returns to hostd, which spends it before it hands the room its secrets.

**THE ROOM IS DERIVED FROM THE PLUGIN'S FILES IN THE STORE AND FROM NOTHING ELSE** (`core.plugins.app.roomspec.stored_room`, which
hostd re-derives from the same files), never taken from a caller, so a start cannot ask for a ticket about a room the owner did
not accept. The sentinel cannot read those files; it binds what it is told, and the second wall is the holder of the vault, which
checks the same facts against the same file.

**THE TICKET IS ON THE ROOM'S DIGEST** (`RoomSpec.digest()`), the one the broker recomputes for the start it performs
(`Broker._secrets`), and not on the accepted spec's own digest, which the room carries as its `workload`.

**THE TURN'S OWN CAPABILITY, NOT THE STANDING TOKEN.** `gateway_client.authorize` presents the capability in
flight; a start under the standing token is refused at the sentinel (`trace-needs-capability`).
"""

from __future__ import annotations

from dataclasses import dataclass

from core.plugins.app.roomspec import PluginRoom
from core.workload.spec import RoomSpec
from core.security import gateway_client
from core.types import MEMORY_NS

__all__ = ["RoomTicket", "TOOL", "room_ticket"]

#: The `/authorize` tool name of a room start: `roomStartTool` in `gateway/internal/server/roomstart.go`.
TOOL = "room_start"


@dataclass(frozen=True)
class RoomTicket:
    """A live room-start ticket and the room it is on, which the start posts and hostd is shown with the ticket."""

    ticket: str
    #: The derived room, `spec_digest` set: what the broker is asked to start (with an image of its own, from E8).
    spec: RoomSpec
    #: The tools the room's spec offers.
    tools: tuple[str, ...]

    @property
    def digest(self) -> str:
        return self.spec.spec_digest


def room_ticket(room: PluginRoom, *, trace_id: str, span_id: str, ns: str = MEMORY_NS,
                timeout_s: float = 5.0, lineage: dict | None = None) -> tuple[RoomTicket | None, str]:
    """`(the ticket, "")`, or `(None, the sentence saying why not)`, for the already derived `room`. Fails closed: a refusal, an
    allow that minted no ticket and an unreachable sentinel all start nothing.

    `lineage` is the run's own (`subagents.lineage_of`: `parent_trace_id`, `parent_span_id`, `depth`), for a run that is a subagent: its capability was minted
    under that lineage (`/turns/child`), and the sentinel refuses a call that presents the capability with any other (`trace-not-yours`). A start that left it off
    was refused for every child, so none could read a file in a room. It names nothing the capability does not already hold: the sentinel compares
    it with the lineage it minted, and the child's reach is still its own scope's."""
    spec = room.spec
    decision = gateway_client.authorize(
        trace_id=trace_id, span_id=span_id, ns=ns, tool=TOOL, timeout_s=timeout_s,
        tool_input={"plugin": spec.plugin, "spec_digest": spec.spec_digest, "secret_names": list(spec.secret_names),
                    "tools": sorted(room.tools)},
        **(lineage or {}))
    if not decision.allowed:
        return None, decision.reason or decision.rule
    if not decision.ticket:
        return None, f"{spec.plugin}: the sentinel allowed the start and minted no ticket"
    return RoomTicket(decision.ticket, spec, room.tools), ""
