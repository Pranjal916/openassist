"""Loading a skill into a turn, and what a loaded skill takes away from it.

A bundled skill is read from the code tree and checked against its policy pin, never a registry row.

A loaded skill can only tighten the run: a bundled skill's `tools:`, or a plugin skill's `allowed-tools`,
narrow every later call. Enforced at dispatch (`refusal`), not by changing the offered list, so prefix
caches keep hitting; the refusal names the skill. The record lives in this process, so a leg resumed
elsewhere starts unnarrowed until it reloads: a known gap, in the safe direction.
"""

from __future__ import annotations

import sqlite3
import threading
from collections.abc import Iterable

from core.agent.context import skillblock
from core.skills import bundled as bundled_mod
from core.skills import frontmatter
from core.skills import registry as skills_mod
from core.types import FailedAnswer

__all__ = ["load_skill", "refusal", "narrowed_by", "forget"]

_lock = threading.Lock()
#: trace id -> {skill name: its declared `tools:`}; only narrowing skills are kept.
_narrowed: dict[str, dict[str, tuple[str, ...]]] = {}


def narrowed_by(trace_id: str) -> dict[str, tuple[str, ...]]:
    """The skills this run loaded that narrow it, with what each one allows."""
    with _lock:
        return dict(_narrowed.get(trace_id, {}))


def _prune(conn) -> None:
    """Drop entries of runs that can never run again (no row, or ended `ok`).

    Others can still resume, so they stay. Pruned on each narrowing load; a failed read keeps everything."""
    with _lock:
        traces = list(_narrowed)
    for trace in traces:
        try:
            row = conn.execute("SELECT status FROM runs WHERE trace_id = ?",
                               (trace,)).fetchone()
        except sqlite3.Error:
            return
        if row is None or row["status"] == "ok":
            forget(trace)


def forget(trace_id: str) -> None:
    """Drop a run's record (tests, and a caller that knows the run is over)."""
    with _lock:
        _narrowed.pop(trace_id, None)


def refusal(trace_id: str, tool: str, offer: Iterable[str]) -> str | None:
    """The sentence refusing `tool`, or None. The allowed set is a subset of `offer`; an MCP tool not named is removed too."""
    declared = narrowed_by(trace_id)
    if not declared:
        return None
    names = sorted({*offer, tool})
    if tool in bundled_mod.narrow_tools(names, declared.values()):
        return None
    by = ", ".join(sorted(s for s, tools in declared.items() if tool not in tools))
    kept = ", ".join(bundled_mod.narrow_tools(names, declared.values())) or "no tools"
    return (f"{tool} is not available for the rest of this turn: the {by} skill, which you "
            f"loaded, narrowed it to {kept}. Nothing ran.")


def load_skill(conn, ns: str, arguments: dict, *, trace_id: str = "") -> str:
    """One granted skill's text, by name, resolved through the same gate the listing came from (`sources.resolve`).

    A second derivation here would be a second answer; a name outside the grant gets a sentence.
    """
    wanted = str((arguments or {}).get("name") or "").strip()
    if not wanted:
        return FailedAnswer("load_skill needs a name — the one listed in your instructions.",
                            "malformed_call")
    if skills_mod.is_reserved(wanted):
        # A bundled name never reaches the registry: its grant is its pin.
        return _load_bundled(wanted, trace_id, conn)
    # Deferred: `core.agent.context.sources` imports back into the loop.
    from core.agent.context import sources as sources_mod

    granted = {g["name"] if isinstance(g, dict) else g.name
               for g in sources_mod.resolve(conn, ns).skills}
    if wanted not in granted:
        offered = ", ".join(sorted(granted)) or "none"
        return (f"{wanted!r} is not a skill this run may load. Available: {offered}.")
    row = next((s for s in skills_mod.all_skills(conn) if s.name == wanted), None)
    # The row, not its `path`: `body_of` resolves the bundle by name.
    text = skillblock.body_of(row)
    if not text:
        return (f"{wanted!r} is registered but its files are not on disk, so there is "
                f"nothing to load. Nothing about this turn changed.")
    if str(getattr(row, "source", "") or "").startswith("plugin:") and trace_id:
        # A plugin's skill narrows to its `allowed-tools`, pinned at install; none named narrows to nothing.
        _prune(conn)
        with _lock:
            _narrowed.setdefault(trace_id, {})[wanted] = _allowed_tools(text)
    return skillblock.fence_if_third_party(row, wanted, text)


def _allowed_tools(text: str) -> tuple[str, ...]:
    """The `allowed-tools` a plugin skill's frontmatter names (space or comma separated), or () when it names none."""
    match = frontmatter.FENCE.match(text)
    asked = frontmatter.parse(match.group(1)).get("allowed-tools") if match else None
    return tuple(asked.replace(",", " ").split()) if isinstance(asked, str) else ()


def _load_bundled(name: str, trace_id: str, conn=None) -> str:
    """A bundled skill's text through the one pinned read, and the narrowing it declares."""
    try:
        found = bundled_mod.read(name)
    except (OSError, ValueError) as exc:
        return f"{name!r} is a bundled skill and it was refused: {exc}. Nothing about this turn changed."
    if not bundled_mod.is_on(found):
        return (f"{name!r} is a bundled skill that is off on this machine: policy `skills` "
                f"does not list it by name. Nothing about this turn changed.")
    if found.tools is not None and trace_id:
        if conn is not None:
            _prune(conn)
        with _lock:
            _narrowed.setdefault(trace_id, {})[name] = found.tools
    return found.text
