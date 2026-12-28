"""One parked call, run once, on the owner's tap, with no model (docs/specs/park-resume.md).

The console decides and mints a perform capability confined by the sentinel to this one call; the agent's
`/perform` runs `perform_here` under it (a room call is the agent's). It is a turn's plugin call without the
turn, and the capability opens nothing else. No card and no park: a call not allowed "did not run", with its
reason. The answer is data, struck by the broker and again here; no model reads it.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from core.plugins.adapters import policystore
from core.rooms.domain.ticket import wire_name
from core.sandbox.rooms import RoomsBroker
from core.security import capability, gateway_client
from core.tools.mcp_session import Failure, McpUnavailable, RoomSession

__all__ = ["KEPT_SAYS", "Performed", "Tap", "kept", "perform_here"]

#: Why a kept plugin's parked step is not run from a card: its session ended with the task, and a fresh room would act on another page.
KEPT_SAYS = "This step was for a session of {plugin} that closed when its task ended, so it cannot run from a card. You can deny it."


def kept(plugin: str, store: policystore.PolicyStore | None = None) -> bool:
    """Whether `plugin`'s spec keeps its room for a chat (`RoomSpec.keep`); an unreadable plugin is not."""
    held = (store or policystore.files()).read(plugin)
    return held is not None and bool(held.spec.session)


@dataclass(frozen=True)
class Tap:
    """The owner's decision on one card, as `decide()` signed it: what the sentinel checks against the call in front of it. No scope: a tap
    on a morning card is for once."""

    approval_id: str
    digest: str
    sha256: str
    mac: str
    decided_at: str

    def complete(self) -> bool:
        """The id, the reading and the fingerprint, and the tag with the time it was made, together or (on an install that holds no key and so
        signs nothing) not at all: the sentinel is what refuses a tap its key says is not the console's."""
        return all((self.approval_id, self.digest, self.sha256)) and bool(self.mac) == bool(self.decided_at)

    @classmethod
    def from_wire(cls, raw: object) -> "Tap | None":
        if not isinstance(raw, dict):
            return None
        tap = cls(*(str(raw.get(key) or "") for key in ("approval_id", "digest", "sha256", "mac", "decided_at")))
        return tap if tap.complete() else None

    def to_wire(self) -> dict[str, str]:
        return {"approval_id": self.approval_id, "digest": self.digest, "sha256": self.sha256, "mac": self.mac,
                "decided_at": self.decided_at}


@dataclass(frozen=True)
class Performed:
    """What the agent reports of one parked call. `data` is the tool's answer; without it `says` is why there is none. The sentinel's
    yes is the console's to learn from `/parks/settle`, never from this: the agent can spend the tap and never reach the room."""

    data: Mapping[str, Any] | None
    says: str = ""


def perform_here(plugin: str, tool: str, args: Mapping[str, Any], *, trace: str, span: str, ns: str, cwd: str, tap: Tap,
                 store: policystore.PolicyStore | None = None, broker: RoomsBroker | None = None,
                 authorize: Callable[..., gateway_client.Decision] | None = None) -> Performed:
    """Call the tool once in its own room under the capability in flight. Never raises: any failure is
    `Performed(None, says)` and the room is stopped. No capability is a refusal, since an empty one would fall
    back to the standing token."""
    if not capability.current():
        return Performed(None, "Nothing was run: a parked call is run under the capability the tap minted, and none is in flight.")
    if not tap.complete():
        return Performed(None, "Nothing was run: the tap on this card is not whole.")
    files = store or policystore.files()
    try:
        if kept(plugin, files):
            return Performed(None, "Nothing was run: " + KEPT_SAYS.format(plugin=plugin))
        session = RoomSession(plugin, store=files, broker=broker or RoomsBroker(), trace_id=trace)
        try:
            return _asked(session, plugin, tool, dict(args), trace=trace, span=span, ns=ns, cwd=cwd, tap=tap,
                          authorize=authorize or gateway_client.authorize)
        finally:
            session.close()
    except Exception as exc:                                                                # noqa: BLE001
        return Performed(None, f"{plugin}: the call stopped on an error ({type(exc).__name__}).")


def _asked(session: RoomSession, plugin: str, tool: str, args: dict[str, Any], *, trace: str, span: str, ns: str, cwd: str, tap: Tap,
           authorize: Callable[..., gateway_client.Decision]) -> Performed:
    try:
        boot = session.boot_id()
    except McpUnavailable as exc:
        return Performed(None, str(exc))
    wire = wire_name(plugin, tool)
    verdict = authorize(
        trace_id=trace, span_id=span, ns=ns, tool=wire, tool_input=args, cwd=cwd, declared_tools=[wire], runner_boot=boot,
        approval_id=tap.approval_id, approved_tool=wire, approved_digest=tap.digest, approved_sha256=tap.sha256,
        approval_mac=tap.mac, approval_decided_at=tap.decided_at)
    if not verdict.allowed:
        return Performed(None, f"The sentinel did not run this [{verdict.rule}]: {verdict.reason}")
    answer = session.structured(tool, args, ticket=verdict.exec_ticket, ns=ns)
    return Performed(None, str(answer)) if isinstance(answer, Failure) else Performed(answer)
