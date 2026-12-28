"""The tools pin: how the tool list a server advertises becomes the one hash its room is held to.

A tool's hash is the sha256 of its canonical JSON (sorted keys, no whitespace) as the server sent it. The pin is the
sha256 of the canonical JSON of `[{name, sha256}]` sorted by name. A spec stores the pairs and not the list, so the
pin is computable from either, and the order a server lists its tools in is not part of it. The one encoding: the
derived spec, the room's pin and the bridge's live check all come through here (`tests/plugins/test_tools_pin.py`).

**A ROOM'S LIST IS PINNED AS ITS INSTALL ROOM LISTED IT** (`as_installed`). The install room starts with no secret, so a launch value that
holds `{{account}}` reaches the server as written, and a server that echoes it (workspace-mcp puts `USER_GOOGLE_EMAIL` in every tool's
`user_google_email` default) lists the placeholder; a room started on a grant lists the owner's account there instead. The broker writes the
account back as the placeholder before it compares, so the one difference a sign-in makes is not drift and every other one still is.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any

from core.workload.canonical import sha256_of

__all__ = ["ACCOUNT", "as_installed", "pin_of_list", "tool_hash", "tool_pins", "tools_pin"]

#: The checked list's one launch placeholder (`core.workload.layout`), as an install room's server echoes it.
ACCOUNT = "{{account}}"


def tool_hash(tool: Mapping[str, object]) -> str:
    return sha256_of(tool)


def tool_pins(tools: Iterable[Mapping[str, object]]) -> tuple[tuple[str, str], ...]:
    """`(name, hash)` for each tool, by name. A tool without a text name, or a name listed twice, has no pin."""
    pairs: list[tuple[str, str]] = []
    for tool in tools:
        name = tool.get("name")
        if not isinstance(name, str):
            raise ValueError("a tool has no text name")
        pairs.append((name, tool_hash(tool)))
    pairs.sort()
    if len({name for name, _ in pairs}) != len(pairs):
        raise ValueError("a tool is listed twice")
    return tuple(pairs)


def tools_pin(pins: Iterable[tuple[str, str]]) -> str:
    return sha256_of([{"name": name, "sha256": sha} for name, sha in sorted(pins)])


def pin_of_list(tools: Iterable[Mapping[str, object]]) -> str:
    return tools_pin(tool_pins(tools))


def as_installed(tools: Iterable[Mapping[str, object]], account: str) -> list[Any]:
    """`tools` with every `account` in a key or a string written back as `{{account}}`: the list as the install room's server sent it, when
    `account` is what the room's launch filled the placeholder with. With no account, the list as it is."""
    def back(value: object) -> object:
        if isinstance(value, str):
            return value.replace(account, ACCOUNT)
        if isinstance(value, list):
            return [back(item) for item in value]
        if isinstance(value, Mapping):
            return {back(key): back(item) for key, item in value.items()}
        return value
    return [back(tool) for tool in tools] if account else list(tools)
