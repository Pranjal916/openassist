"""What "on this machine" names, as a leaf: the one literal and the one test of it.

Imports nothing, so `core.types`, `core.memory` and the router can take it at module level without a hidden
cycle. Which model a role names is `core.inference.resolve`'s to say, never here.
"""

from __future__ import annotations

__all__ = ["LOCAL_PROVIDER_SLUG", "ON_THIS_MACHINE", "FOLLOWS_CHAT", "on_machine_value"]

#: The catalog row that is this machine's Ollama: a literal, not a catalog read, because callers are hot
#: paths. `tests/inference/test_role_levers_route.py` asserts the shipped catalog still marks this row
#: on-machine.
LOCAL_PROVIDER_SLUG = "ollama-local"

#: A background chain member meaning "whichever model this machine has" (migrated from `job_class=local`).
#: `core.inference.resolve` expands it to the first model `ollama-local` lists, else refuses: it never becomes
#: another provider's, runs contained (`core.agent.loop.executors`), and is never retried on the chat chain.
ON_THIS_MACHINE = f"{LOCAL_PROVIDER_SLUG}/*"

#: A background chain member meaning "your chat models, as they are now" (from `job_class=chat`); `resolve`
#: expands it to the current chat chain each time.
FOLLOWS_CHAT = "chat/*"


def on_machine_value(value: str) -> bool:
    """Is this `<slug>/<model>` one of this machine's own? For narrowing a picker's list."""
    return value.startswith(f"{LOCAL_PROVIDER_SLUG}/")
