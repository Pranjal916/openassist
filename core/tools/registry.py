"""One record per tool the loop can run (`Tool`), and what one call of it is handed (`ToolContext`).

A tool's traits are fields of its record; the sets the loop branches on (`toolbox.PARALLEL_SAFE`,
`toolbox.PERFORMED_BY_THE_GATEWAY`, `mode.READ_ONLY`, `toolflag.MEMORY_TOOLS`) are read off them, and no tool
name is compared in `core/agent` or `core/agent/loop` (`tests/architecture/test_one_tool_registry.py`). Built-ins
register beside their implementation; a plugin tool is made per run by `core.tools.mcp.Attached.tool`, never
registered here. Fields are declared, never derived: `parallel_safe` and `read_only` are opt-in, so a new tool
runs alone as a write.
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

__all__ = ["Tool", "ToolContext", "AGENT", "MEMORY", "RUNNER", "GATEWAY", "ROOM", "CATALOG",
           "register", "get", "names", "performer", "read_only", "parallel_safe"]

#: Who performs a call, `Tool.performed_by`. This process, answering in a sentence.
AGENT = "agent"
#: The memory door (`core.memory.door`), which logs each call.
MEMORY = "memory"
#: The runner's `/workspace`, on the sentinel's exec ticket; on the host lane that runner is this process (`core.agent.bash`).
RUNNER = "runner"
#: The gateway, which decides and performs the call in one round trip (`toolbox.run_through_the_gateway`).
GATEWAY = "gateway"
#: A plugin's room (`core.tools.mcp.Attached.call`).
ROOM = "room"
#: The run's attached plugins, from their catalogue (`core.tools.mcp.Attached.find`).
CATALOG = "catalog"


@dataclass(frozen=True)
class ToolContext:
    """What one call is handed besides its arguments. `conn`, `ns` and `cwd` are the run's; the rest is the
    call's own.

    `span_id` is the model's call id (the gateway's ledger key). `approval_id` ties an audit row to the
    owner's tap, and `approval` re-presents it to the gateway so a resumed call does not pause twice. `wall_s`
    is the run's wall clock left (None: no limit). `ticket` is the sentinel's exec ticket and `reauthorize`
    the one retry after `wrong_boot` (`core.agent.bash`); `posture` is the sentinel's on this call, read by
    the memory tools. `rooms` is the run's `core.tools.mcp.Attached`, for `tool_search`.
    """

    conn: Any
    ns: str
    cwd: Any
    client: Any = None
    model: str | None = None
    trace_id: str = ""
    span_id: str = ""
    approval_id: str | None = None
    approval: Any = None
    conversation: str = ""
    wall_s: float | None = None
    ticket: str = ""
    reauthorize: Callable[[], str] | None = None
    posture: Any = None
    rooms: Any = None


@dataclass(frozen=True)
class Tool:
    """One tool: its name, the schema a model is shown (None if offered to none), how a call runs, and its
    traits.

    `parallel_safe`: running it twice or beside another such call changes nothing; each is also `read_only`,
    except the gateway-performed reads (`web_fetch`, `web_search`), judged by rule
    (`core.security.presence.BUILTIN_BY_RULE`). `read_only`: it changes nothing, so an unapproved plan may
    hold it and a steer does not stop it.
    """

    name: str
    spec: Mapping[str, Any] | None
    run: Callable[[dict, ToolContext], Any]
    parallel_safe: bool = False
    read_only: bool = False
    performed_by: str = AGENT

    def __post_init__(self) -> None:
        if self.parallel_safe and not (self.read_only or self.performed_by == GATEWAY):
            raise ValueError(f"{self.name} is parallel-safe and not read-only: a tool that runs beside others only reads")


_TOOLS: dict[str, Tool] = {}


def register(tool: Tool) -> Tool:
    """Add `tool`, and hand it back so its module can keep it by name."""
    _TOOLS[tool.name] = tool
    return tool


def get(name: str) -> Tool | None:
    return _TOOLS.get(name)


def names(**fields: Any) -> frozenset[str]:
    """The registered names whose record has every one of `fields`: `names(read_only=True)`."""
    return frozenset(tool.name for tool in _TOOLS.values() if all(getattr(tool, key) == value for key, value in fields.items()))


def performer(name: str) -> str:
    """Who performs `name` (`Tool.performed_by`); "" for a name nothing registered, a plugin's included."""
    tool = _TOOLS.get(name)
    return tool.performed_by if tool is not None else ""


def read_only(name: str) -> bool:
    tool = _TOOLS.get(name)
    return tool is not None and tool.read_only


def parallel_safe(name: str) -> bool:
    tool = _TOOLS.get(name)
    return tool is not None and tool.parallel_safe
