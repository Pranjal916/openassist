"""The turn flag `tools`: `memory` (read and search memory only), `without:<plugin>` (this turn only) or `heavy`.

`memory` and `without:` only narrow. `heavy` is the one that adds: the `heavy` tool, to that foreground chat turn alone
(`core.agent.subagents.spawn._offered_by_role`). Only the console's owner door sets it (`/heavy`, `core/api/v1/chat.py`); a model never
can, because no tool writes a run's route. Any other value is a 400 naming the allowed ones, never a quiet no-op. Recorded as a fired
rule on `runs.route`, which every resumed leg reads, and enforced by `core.agent.gate`.
"""
from __future__ import annotations

import dataclasses
import re
import sqlite3

from core.agent import toolbox as tools_mod

__all__ = ["ALLOWED", "HEAVY", "HEAVY_COMMAND", "HEAVY_FRAMING", "heavy_question", "heavy_of_run", "MEMORY", "MEMORY_TOOLS", "RULE", "WITHOUT", "normalise", "mark", "of_run", "without_of_run", "memory_only", "narrowed"]

MEMORY = "memory"
#: `without:<plugin>`: every tool the turn would have, minus the named plugin's (never a grant, so it is a narrowing like `memory`).
WITHOUT = "without:"
#: The owner asked this turn's question in Heavy (`core.agent.subagents.heavy`); the composer's command for it is `HEAVY_COMMAND`.
HEAVY = "heavy"
HEAVY_COMMAND = "/heavy"
#: The console's line beside a Heavy question: the model calls the tool, the owner never has to name it.
HEAVY_FRAMING = "(The user asked this in Heavy: call heavy once with their question, then join, then answer as its result says.)"
ALLOWED = (MEMORY, f"{WITHOUT}<plugin>", HEAVY)
_PLUGIN = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
#: The registry names a `tools=memory` turn is offered: the memory door's reads only.
MEMORY_TOOLS = tools_mod.MEMORY_READS
RULE = "tools-narrowed"


def normalise(raw) -> str | None:
    """The flag a caller named, or None when it named none; ValueError for any other value."""
    if raw is None:
        return None
    if raw in (MEMORY, HEAVY) or (isinstance(raw, str) and raw.startswith(WITHOUT) and _PLUGIN.fullmatch(raw[len(WITHOUT):])):
        return raw
    raise ValueError(f"tools must be one of {list(ALLOWED)}, got {raw!r}")


def mark(route, flag: str | None):
    if not flag:
        return route
    return dataclasses.replace(route, rules_fired=(*route.rules_fired, f"{RULE}({flag})"))


def of_run(conn: sqlite3.Connection, trace_id: str) -> str | None:
    """`memory` when this run's route carries the flag, else None. A run with no row is None."""
    row = conn.execute("SELECT route FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    return MEMORY if row and row[0] and f"{RULE}({MEMORY})" in str(row[0]) else None


def heavy_question(text: str) -> str | None:
    """The question after `/heavy`, or None when `text` does not start with the command (`/heavyweight` is an ordinary question)."""
    head, _, rest = text.partition(" ") if not text.startswith(HEAVY_COMMAND + "\n") else (HEAVY_COMMAND, "", text[len(HEAVY_COMMAND):])
    return rest.strip() if head == HEAVY_COMMAND else None


def heavy_of_run(conn: sqlite3.Connection | None, trace_id: str | None) -> bool:
    """Whether the owner flagged this run Heavy. A missing or unreadable row is not: the flag only ever adds a tool, so it fails off."""
    if conn is None or not trace_id:
        return False
    try:
        row = conn.execute("SELECT route FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    except sqlite3.Error:
        return False
    return bool(row and row[0] and f"{RULE}({HEAVY})" in str(row[0]))


def without_of_run(conn: sqlite3.Connection, trace_id: str | None) -> str | None:
    """The plugin this run is sent without, or None (also for a missing or unreadable row); only ever takes away."""
    if not trace_id:
        return None
    try:
        row = conn.execute("SELECT route FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    except sqlite3.Error:
        return None
    found = re.search(rf"{RULE}\({re.escape(WITHOUT)}({_PLUGIN.pattern})\)", str(row[0])) if row and row[0] else None
    return found.group(1) if found else None


def memory_only(offered) -> bool:
    """Is this offered set the flag's (or narrower)? Then nothing outside it is run, MCP included."""
    return offered is not None and frozenset(offered) <= MEMORY_TOOLS


def narrowed(offered: frozenset[str], flag: str | None) -> frozenset[str]:
    return offered & MEMORY_TOOLS if flag == MEMORY else offered
