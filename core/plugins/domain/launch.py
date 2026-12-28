"""A plugin's launch document: Agent Plugins 1.0's `mcp.json`, `{"mcpServers": {<name>: {command, args, env}}}` (`docs/specs/plugins.md`).

Launch lives here and in no permissions block. stdio only (a remote server is outside P1). The command is one token and no
shell, named or reached through `env`; any other launcher is the sealed room's to contain. `{{account}}` is the one placeholder
and only an environment value takes it. Arguments and values are single lines, passed as argv and never spliced into a script.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from typing import Any

from core.plugins.domain.fields import exact, text, texts
from core.workload.spec import NAME, ENV_NAME
from core.workload import egress, trust

__all__ = ["Launch", "one", "parse", "variable"]

_SHELLS = frozenset({"sh", "bash", "dash", "zsh", "ash", "ksh", "mksh", "csh", "tcsh", "fish", "rbash", "pwsh", "busybox"})
_LINE = r"[^\x00-\x1f]{0,1024}"
_ARGUMENT = r"(?:(?!\{\{)[^\x00-\x1f]){0,1024}"


@dataclass(frozen=True)
class Launch:
    server: str
    command: str
    args: tuple[str, ...] = ()
    env: tuple[tuple[str, str], ...] = ()

    def to_dict(self) -> dict[str, Any]:
        """The document for this server alone, in the one spelling `parse` reads back to an equal `Launch`."""
        return {"mcpServers": {self.server: {"type": "stdio", "command": self.command, "args": list(self.args),
                                             "env": dict(self.env)}}}


def variable(raw: object, where: str) -> str:
    """An environment variable's name, and not one of the room's proxy settings (one set here would route the room around its ACL) nor a TLS trust
    store or a switch for verification (`trust.owned`): certificate verification is never switched off, and a pinned certificate is the broker's to mount."""
    name = text(raw, ENV_NAME.pattern, where)
    if egress.proxy_owned(name):
        raise ValueError(f"{where}: a proxy variable, which the room's proxy settings own")
    if trust.owned(name):
        raise ValueError(f"{where}: a TLS trust setting, which the room's pinned certificate owns, or a switch for verification, which is never set")
    return name


def _program(word: str) -> str:
    """The name a word runs as. A path to a directory (`sh/`, `/bin/sh/.`) names no program, and its basename would be empty or a dot."""
    if word.endswith("/") or posixpath.basename(word) in (".", ".."):
        raise ValueError("mcpServers.command: a directory, not a program")
    return posixpath.basename(word)


def _shell_reached(words: list[str]) -> bool:
    """Env takes `NAME=value` words (GNU env: any word with an `=`) and then the program; an option could split a string into one."""
    while words:
        name = _program(words[0])
        if name in _SHELLS:
            return True
        if name != "env":
            return False
        words = words[1:]
        while words and not words[0].startswith("-") and "=" in words[0]:
            words = words[1:]
        if words and words[0].startswith("-"):
            raise ValueError("mcpServers.args: env takes no option here, so it cannot hide a shell")
    return False


def _env(raw: object) -> tuple[tuple[str, str], ...]:
    if not isinstance(raw, dict):
        raise ValueError("mcpServers.env: not an object")
    pairs = tuple(sorted((variable(k, "mcpServers.env"), text(v, _LINE, "mcpServers.env.value")) for k, v in raw.items()))
    if any(m != "{{account}}" for _, v in pairs for m in re.findall(r"\{\{.*?\}\}", v)):
        raise ValueError("mcpServers.env.value: {{account}} is the one placeholder")
    return pairs


def _launch(name: object, raw: object) -> Launch:
    body = exact(raw, ("command",), "mcpServers", optional=("type", "args", "env"))
    if body.get("type", "stdio") != "stdio":
        raise ValueError("mcpServers.type: stdio only")
    command = text(body["command"], r"[A-Za-z0-9._/-]+", "mcpServers.command")
    args = texts(body.get("args", []), _ARGUMENT, "mcpServers.args")
    if _shell_reached([command, *args]):
        raise ValueError("mcpServers.command: a shell, which runs whatever its arguments say")
    if any(trust.flag(word) for word in (command, *args)):     # every word: an image's command is its entrypoint's arguments, word 0 included
        raise ValueError("mcpServers.args: a flag that names a TLS trust store or turns verification off, which a launch never sets")
    return Launch(text(name, NAME, "mcpServers"), command, args, _env(body.get("env", {})))


def parse(raw: object) -> tuple[Launch, ...]:
    servers = exact(raw, ("mcpServers",), "launch")["mcpServers"]
    if not isinstance(servers, dict) or not servers:
        raise ValueError("mcpServers: a non-empty object of servers by name")
    return tuple(_launch(name, server) for name, server in sorted(servers.items()))


def one(raw: object) -> Launch:
    """The launch of a spec, which is one server's: a document naming several is a plugin of several rooms, each with its own spec."""
    launches = parse(raw)
    if len(launches) != 1:
        raise ValueError("launch: one server's document")
    return launches[0]
