"""Registration hook: approvals must trigger a subagent's cleanup without importing it.

`core.agent.subagents` sits one layer above `core.security` in the layers contract
(`pyproject.toml`'s `[tool.importlinter]`). Closing a paused run — a deny, an expiry, a
stop — must still release the web and task grants a subagent's own spawn earned, and
`core.agent.subagents.tasks.release_grants_of` is the function that decides which keys are still
owed: real orchestration (it reads the run's retry prediction through
`core.agent.subagents.escalate` before it decides), not row state, so it stays up there and
reaches down through this slot instead of `core.security.approvals` reaching up for it.
`core.agent.loop.bootstrap.register_hooks()` registers the real function at start-up.
"""

from __future__ import annotations

from typing import Protocol


class ReleaseSubagentGrants(Protocol):
    def __call__(self, conn, trace_id: str, *, retry_decided: bool = False) -> list[str]: ...


_release_subagent_grants: ReleaseSubagentGrants | None = None


def register_release_subagent_grants(fn: ReleaseSubagentGrants) -> None:
    global _release_subagent_grants
    _release_subagent_grants = fn


def release_subagent_grants(conn, trace_id: str, *, retry_decided: bool = False) -> list[str]:
    if _release_subagent_grants is None:
        raise RuntimeError(
            "core.security.hooks.release_subagent_grants was never registered — the "
            "process composing approvals must call core.agent.loop.bootstrap.register_hooks() "
            "at start-up before a run can be closed"
        )
    return _release_subagent_grants(conn, trace_id, retry_decided=retry_decided)


class UnreadableCall(Protocol):
    def __call__(self, tool: str, arguments: dict) -> str | None: ...


#: `core.agent.toolbox.unreadable`: whether a call's arguments leave its tool nothing it can run. The tool schemas it reads sit in
#: `core.agent`, above this layer, so a card's Deny-only flag (`approval_card.unreadable_call`) reaches it through this slot.
_unreadable_call: UnreadableCall | None = None


def register_unreadable_call(fn: UnreadableCall) -> None:
    global _unreadable_call
    _unreadable_call = fn


def unreadable_call(tool: str, arguments: dict) -> str | None:
    if _unreadable_call is None:
        raise RuntimeError("core.security.hooks.unreadable_call was never registered — the process composing approvals must call "
                           "core.agent.loop.bootstrap.register_hooks() at start-up before a card is served or decided")
    return _unreadable_call(tool, arguments)
