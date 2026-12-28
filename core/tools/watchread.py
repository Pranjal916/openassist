"""A space's watch rule, read: the console's side and the agent's (`docs/specs/spaces.md`).

A room call is the agent's (`core.rooms.domain.grants`): `WatchReads.read` checks the standing, mints the turn
and pushes `{plugin, tool, args}` to the agent's `/read`, so stranger output stays out of the process holding
the standing bearer. With no agent (`cell.configured()` false) the console reads in place.

`read_here` is a turn's plugin call, `unattended` (an Ask is a refusal, never a card). Read-only has two walls:
`core.plugins.adapters.reads.standing` (the files seal the tool a read at Allow) and the `space-watch` job
scope (`JOB`), which admits only declared reads. The answer is data, struck until nothing changes; no model
reads it.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Mapping
from typing import Any

from core.clients import cell as cell_client
from core.plugins.adapters import policystore
from core.plugins.adapters.reads import standing
from core.plugins.ports import Read, Standing
from core.rooms.domain.ticket import wire_name
from core.sandbox.rooms import RoomsBroker
from core.security import capability, gateway_client, turn
from core.tools.mcp_session import Failure, McpUnavailable, RoomSession, TimedOut
from core.types import MEMORY_NS

__all__ = ["FAILED", "JOB", "REFUSED", "TIMED_OUT", "TRACE_PREFIX", "WatchReads", "read_here"]

#: The trace of a read begins with this, then the space and the rule and a nonce, so the sentinel's audit says whose read it was.
TRACE_PREFIX = "space-watch:"

#: The `jobs` entry of `config/policy.json` a read's capability is minted from: `job:space-watch`, one for
#: every space, scoped to plugin reads only.
JOB = "space-watch"

#: `Read.outcome`'s words for a read that has no answer.
REFUSED, FAILED, TIMED_OUT = "refused", "failed", "timed_out"


def read_here(plugin: str, tool: str, args: Mapping[str, Any], *, trace: str, store: policystore.PolicyStore | None = None,
              broker: RoomsBroker | None = None, authorize: Callable[..., gateway_client.Decision] | None = None) -> Read:
    """Call the tool once in a room of its own, under the capability in flight (`core.security.capability`), in the process that may call a
    room. Asks `standing` first. Never raises: any failure, a refusal included, is `Read(None, says)`, and the room is stopped."""
    files = store or policystore.files()
    if not (now := standing(files, plugin, tool)).on:
        return Read(None, now.says, REFUSED)
    try:
        session = RoomSession(plugin, store=files, broker=broker or RoomsBroker(), trace_id=trace)
        try:
            return _asked(session, plugin, tool, dict(args), trace, authorize or gateway_client.authorize)
        finally:
            session.close()
    except Exception as exc:                                                                # noqa: BLE001
        return Read(None, f"{plugin}: the read stopped on an error ({type(exc).__name__}).", FAILED)


def _asked(session: RoomSession, plugin: str, tool: str, args: dict[str, Any], trace: str,
           authorize: Callable[..., gateway_client.Decision]) -> Read:
    try:
        boot = session.boot_id()
    except McpUnavailable as exc:
        return Read(None, str(exc), FAILED)
    wire = wire_name(plugin, tool)
    verdict = authorize(trace_id=trace, span_id=f"read-{uuid.uuid4().hex[:12]}", ns=MEMORY_NS, tool=wire, tool_input=args,
                        declared_tools=[wire], unattended=True, runner_boot=boot)
    if not verdict.allowed:
        return Read(None, f"The sentinel refused this read [{verdict.rule}]: {verdict.reason}", REFUSED)
    answer = session.structured(tool, args, ticket=verdict.exec_ticket, ns=MEMORY_NS)
    if isinstance(answer, Failure):
        return Read(None, str(answer), TIMED_OUT if isinstance(answer, TimedOut) else FAILED)
    return Read(answer)


class WatchReads:
    """`core.plugins.ports.Reads` for the console. Each collaborator is the process's own by default; a test supplies it."""

    def __init__(self, *, store: policystore.PolicyStore | None = None, begin: Callable[..., str] = turn.begin_turn,
                 end: Callable[[str], None] = turn.end_turn, push: Callable[..., dict[str, Any]] = cell_client.post_read,
                 remote: Callable[[], bool] = cell_client.configured, here: Callable[..., Read] = read_here) -> None:
        self._store, self._begin, self._end, self._push, self._remote, self._here = store, begin, end, push, remote, here

    def _files(self) -> policystore.PolicyStore:
        return self._store or policystore.files()

    def standing(self, plugin: str, tool: str) -> Standing:
        return standing(self._files(), plugin, tool)

    def read(self, plugin: str, tool: str, args: Mapping[str, Any], *, on_behalf: str) -> Read:
        try:
            return self._read(plugin, tool, dict(args), on_behalf)
        except Exception as exc:                                                            # noqa: BLE001
            return Read(None, f"{plugin}: the read stopped on an error ({type(exc).__name__}).", FAILED)

    def _read(self, plugin: str, tool: str, args: dict[str, Any], on_behalf: str) -> Read:
        if not (now := self.standing(plugin, tool)).on:
            return Read(None, now.says, REFUSED)
        trace = f"{TRACE_PREFIX}{on_behalf}:{uuid.uuid4().hex[:12]}"
        try:
            held = self._begin(trace, job=JOB)
        except turn.MintRefused as exc:
            return Read(None, f"The sentinel would not begin a turn for this read ({exc}).", REFUSED)
        if not held:
            return Read(None, "This console holds no sentinel bearer, so nothing was read.", FAILED)
        try:
            if not self._remote():
                with capability.use(held):
                    return self._here(plugin, tool, args, trace=trace)
            return self._pushed(plugin, tool, args, trace, held)
        finally:
            self._end(trace)

    def _pushed(self, plugin: str, tool: str, args: dict[str, Any], trace: str, held: str) -> Read:
        try:
            answer = self._push(plugin, tool, args, trace_id=trace, capability=held)
        except (cell_client.CellUnavailable, cell_client.CellRefused) as exc:
            return Read(None, f"The agent could not take this read: {exc}", FAILED)
        data = answer.get("data")
        if isinstance(data, dict):
            return Read(data)
        outcome = answer.get("outcome")
        return Read(None, str(answer.get("says") or "The agent answered this read with nothing."),
                    outcome if outcome in (REFUSED, TIMED_OUT) else FAILED)
