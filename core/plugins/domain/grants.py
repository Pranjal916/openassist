"""What a grant leaves out of a plugin: the tools whose scopes it lacks.

The spec seals each tool's OAuth scopes and Google lets the owner untick some, so a tool needing a missing scope is
off everywhere (offer, sentinel, room, call). Derived, never written: the owner's postures return when the grant
grows. An unknown grant (`None`) leaves all; a spec sealing no scopes narrows nothing; a spec sealing some fails
closed for tools it names none for while the grant is short.
"""

from __future__ import annotations

from collections.abc import Collection, Iterable, Sequence

__all__ = ["lacking"]


def lacking(tool_scopes: Iterable[tuple[str, Sequence[str]]] | None, granted: Collection[str] | None, *, tools: Collection[str] = (),
            card: Collection[str] = ()) -> dict[str, tuple[str, ...]]:
    """`{tool: scopes it lacks}` per left-out tool. With `tools` and `card`, an unscoped tool lacks the card's missing scopes."""
    if granted is None or not tool_scopes:
        return {}
    held, rows = set(granted), list(tool_scopes)
    short = tuple(scope for scope in card if scope not in held)
    named = {tool for tool, _ in rows}
    unnamed = {tool: short for tool in tools if tool not in named} if short else {}
    return {**unnamed, **{tool: missing for tool, scopes in rows if (missing := tuple(scope for scope in scopes if scope not in held))}}
