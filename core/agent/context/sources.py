"""What instruction sources a run gets (skills, tool scope), and every refusal.

Decided here on core's side and obeyed in hostd, which then needs no database. A source the owner may
believe rides the run and does not is a refusal, carried in one list rather than raised: a failure here
never fails the run. `allow` comes from `core.security.rails.global_allow`, the file the Go gateway
verifies against; with no scope the cloud SDK's built-ins would stay reachable.
"""

from __future__ import annotations

import logging
import sqlite3

# Top level: nothing in `core.skills` or `core.tools` imports this back. `core.agent.loop.toolflag` is safe while
# `core/agent/loop/__init__.py` stays import-free and `toolflag` imports only the standard library.
from core.agent.loop import toolflag
from core.security import rails as policy_mod
from core.sessions import rail as rail_mod
from core.skills import bundled as bundled_mod
from core.skills import registry as skills_mod
# Module level: no cycle, and `deferred_imports` has no headroom.
from core.agent.subagents import reader as reader_mod
from core.agent.subagents import slots as subagents_slots
from core.agent.subagents import spawn as spawn_mod
from core.spaces.adapters import reach as reach_mod
from core.spaces.domain.reach import Reach
from core.spaces.ports import StoreError
from core.tools import mcp as mcptools
from core.agent.context import skillblock

logger = logging.getLogger(__name__)

__all__ = ["Sources", "resolve"]


class Sources(tuple):
    """`(skills, refusals, allow)`: what rides, what did not and why, and the tool names the run may call."""

    __slots__ = ()

    @property
    def skills(self) -> tuple:
        return self[0]

    @property
    def refusals(self) -> tuple:
        return self[1]

    @property
    def allow(self) -> tuple:
        return self[2]


def resolve(conn: sqlite3.Connection, ns: str) -> Sources:
    """Everything this run may load in `ns`, with the refusals folded into one list."""
    skills: tuple = ()
    refusals: tuple = ()
    try:
        allowed, said = skills_mod.granted_for_run(conn, ns)
        skills = tuple({"name": g.name, "bundle_sha256": g.bundle_sha256} for g in allowed)
        refusals = tuple(said)
    except Exception as exc:  # noqa: BLE001 - see the module header
        refusals = (f"skill resolution failed, so this run has none: {exc}",)

    # The tool scope fails open when empty (`allow=()` drops `--allowedTools`, leaving every SDK built-in
    # reachable), so an unreadable namespace un-narrows: the refusal below is what makes that visible.
    allow: tuple = ()
    try:
        allow = tuple(policy_mod.global_allow())
    except Exception as exc:  # noqa: BLE001 - same reasoning again
        refusals = (*refusals,
                    f"tool-scope resolution failed, so this run's cloud lane has none: {exc}")

    return Sources((skills, refusals, allow))


# The owned lane's half: the same answer as `resolve`, turned into a prompt block and live servers.


class _BundledRow:
    """A granted bundled skill as `block_for` reads a row: name, path, a trusted source."""

    def __init__(self, name: str) -> None:
        self.name, self.description = name, ""
        self.path, self.source = bundled_mod.bundled_dir() / name, "bundled"


def skills_block(conn: sqlite3.Connection, ns: str) -> str:
    """The skills paragraph for the owned loop's prompt, or `""`; never raises (`resolve` already carries the refusal)."""
    try:
        riding = resolve(conn, ns)
        granted = {g["name"] if isinstance(g, dict) else g.name for g in riding.skills}
        # A reserved name is a bundled skill's; a registry row keeping it must not ride on that grant.
        rows = [s for s in skills_mod.all_skills(conn)
                if s.name in granted and not skills_mod.is_reserved(s.name)]
        # Bundled rows come from the same grant `load_skill` serves.
        bundled = [_BundledRow(n) for n in sorted(granted) if skills_mod.is_reserved(n)]
        return skillblock.block_for([*rows, *bundled], refusals=riding.refusals)
    except Exception:                                                     # noqa: BLE001
        return ""


#: The run and every run above it, by `parent_trace_id`: a task a scheduled task spawned is that task's too. `UNION` ends a walk that loops.
_UNDER_A_JOB = ("WITH RECURSIVE up(trace_id, job, parent) AS (SELECT trace_id, job, parent_trace_id FROM runs WHERE trace_id = ? "
                "UNION SELECT r.trace_id, r.job, r.parent_trace_id FROM runs r JOIN up ON r.trace_id = up.parent) "
                "SELECT 1 FROM up WHERE job IS NOT NULL AND job != '' LIMIT 1")


def reach_of_run(conn: sqlite3.Connection, trace_id: str | None, *, job: str | None = None) -> Reach | None:
    """Which plugins the run's chat sees (its space's, and every-chat ones); None for a run that is no chat (keeps all).

    `job` is the request's, since a job's row says so only later. No trace is a new chat in no space. Raises
    `StoreError` or `sqlite3.Error` when spaces cannot be read."""
    if job or (trace_id and conn.execute(_UNDER_A_JOB, (trace_id,)).fetchone() is not None):
        return None
    return reach_mod.read(conn, rail_mod.space_of_run(conn, trace_id))


def chat_of_run(conn: sqlite3.Connection, trace_id: str | None, *, job: str | None = None) -> str:
    """The chat whose own turn the run is; "" for a subagent, a task or a run of no chat, which keep no room past the turn."""
    if job or not trace_id or conn.execute(_UNDER_A_JOB, (trace_id,)).fetchone() is not None:
        return ""
    row = conn.execute("SELECT conversation_id, parent_trace_id FROM runs WHERE trace_id = ?", (trace_id,)).fetchone()
    return str(row[0]) if row is not None and row[0] and not row[1] else ""


def attach_mcp(conn: sqlite3.Connection, trace_id: str | None = None, *, job: str | None = None, every: bool = False):
    """The plugins of the store this run is offered. Never raises, starts nothing (a room starts on first call).

    A chat gets its space's plugins whole, plus every-chat ones; another space's are only found via
    `tool_search` and ask first (`spacehold`). `every` attaches all (`GET /tools`). Unreadable spaces offer
    none, saying why. A reader gets its one plugin's reads. A plugin failing to start costs only its tools.
    """
    try:
        # A TASK WHOSE SCOPE ADMITS NO PLUGIN READ is offered no plugin: the gateway would refuse each of its tools `scope-outside`.
        if spawn_mod.plugins_withheld(conn, trace_id):
            return mcptools.Attached()
        try:
            reach = None if every else reach_of_run(conn, trace_id, job=job)
        except (StoreError, sqlite3.Error) as exc:
            logger.warning("run %s is offered no plugin: which plugins its chat may use could not be read (%s)", trace_id, exc)
            return mcptools.Attached()
        # A SUBAGENT'S ROOM START carries the lineage its capability was minted under (`subagents.lineage_of`); empty for any other run.
        return mcptools.attach(trace_id=trace_id or "", only=reader_mod.plugin_of(conn, trace_id),
                               lineage=subagents_slots.lineage_of(conn, trace_id or ""),
                               # THIS TURN ONLY: the refusal's "Send without <plugin>'s tools" rides the run's route, so every leg of the turn agrees.
                               without=toolflag.without_of_run(conn, trace_id), reach=reach,
                               chat="" if every else chat_of_run(conn, trace_id, job=job))
    except Exception as exc:                                              # noqa: BLE001
        # `attach` carries its own failures, so this is a bug in it: said once, carried as a refusal.
        logger.warning("MCP attach raised %s: %s", type(exc).__name__, exc)
        failed = mcptools.Attached()
        failed.refusals.append(f"MCP attach failed ({type(exc).__name__}: {exc}), so this "
                               f"run has no MCP servers")
        return failed
