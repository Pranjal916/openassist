"""Registration hook for whether a tool's output arrived from outside.

`core.agent.toolbox.outside_content` sits above `core.jobs` and `core.skills`;
`core.agent.loop.bootstrap.register_hooks()` registers it at start-up. It moves into `core.tools` once the
gateway-performed set is a field there.
"""

from __future__ import annotations

from typing import Callable

_outside_content: Callable[[str, str | None], bool] | None = None


def register_outside_content(fn: Callable[[str, str | None], bool]) -> None:
    global _outside_content
    _outside_content = fn


def outside_content(tool: str, output: str | None = None) -> bool:
    """Did this tool's output arrive from outside? Unregistered, everything did: the callers
    ask it to decide whether a run was clean, and an unmeasured run is not."""
    return True if _outside_content is None else _outside_content(tool, output)
