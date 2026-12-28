"""The turn's own bearer, carried by context rather than by environment.

A capability is minted by the gateway for one turn and is live only while it is. `gateway_client._bearer()`
and `core.clients.hostd._token()` ask here first, so a capability in flight crowds out the standing token.
Set by the agent's `/turn` and `/resume` handlers and by `core.agent.loop.runbus.launch`. `use()` scopes it to a
block; `snapshot_with()` carries it into a new thread, which does not inherit context.
"""

from __future__ import annotations

import contextlib
import contextvars

__all__ = ["current", "use", "clear", "refused", "refusal", "snapshot_with"]

_capability: contextvars.ContextVar[str] = contextvars.ContextVar(
    "openassist_capability", default="")
_refusal: contextvars.ContextVar[str] = contextvars.ContextVar(
    "openassist_capability_refusal", default="")


def current() -> str:
    """The current turn's capability, or "" when none is set. Never raises."""
    return _capability.get()


@contextlib.contextmanager
def use(capability: str):
    """Make `capability` current for the lifetime of this block, then restore what it was.

    An empty string is a no-op set rather than a clear: a caller with nothing to offer
    (minting failed, or there was never a parent to ask) leaves whatever was already
    ambient in place instead of shadowing it with "".
    """
    if not capability:
        yield
        return
    token = _capability.set(capability)
    try:
        yield
    finally:
        _capability.reset(token)


@contextlib.contextmanager
def clear():
    """Force no capability to be current for this block, even if one was already ambient.

    `use("")` is a no-op on purpose; this is for a subagent whose own `/turns/child` mint failed, so the
    parent's capability cannot leak into the child (`trace-not-yours` on every call). A caller that was
    refused one uses `refused(reason)`, so the launch does not run at all.
    """
    token = _capability.set("")
    try:
        yield
    finally:
        _capability.reset(token)


@contextlib.contextmanager
def refused(reason: str):
    """`clear()`, plus the gateway's reason for refusing this launch a capability.

    `turn.enter_for_launch` reads it (`refusal()`) and refuses to run the launch rather than
    mint one through the trusted door: `/turns/begin` states its own lineage and enforces no
    depth ceiling, so it must never answer a `/turns/child` refusal.
    """
    token = _capability.set("")
    reason_token = _refusal.set(reason or "the gateway refused a child capability")
    try:
        yield
    finally:
        _refusal.reset(reason_token)
        _capability.reset(token)


def refusal() -> str:
    """Why the gateway refused this launch a child capability, or "" when it did not."""
    return _refusal.get()


def snapshot_with(capability: str) -> contextvars.Context:
    """A `contextvars.Context` with `capability` current, for `Context.run` inside a new
    thread — which does not inherit a contextvar from the thread that started it.

    `capability` empty just snapshots whatever is already ambient, which is how a caller
    that did not mint its own (an inherited one is already current) still carries it on.
    """
    with use(capability):
        return contextvars.copy_context()


# Wired here: the layering contract puts `core.clients` below `core.security`, so they expose
# `use_bearer_override(fn)` and this reaches down into both.
from core.clients import hostd as _hostd_client  # noqa: E402
from core.clients import web as _web_client  # noqa: E402

_hostd_client.use_bearer_override(current)
_web_client.use_bearer_override(current)
