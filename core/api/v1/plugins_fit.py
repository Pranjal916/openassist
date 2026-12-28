"""WHETHER A PLUGIN'S TOOLS, AT THEIR DEFAULTS, WOULD FILL THE DEFAULT LOCAL MODEL'S WINDOW: the one line an install card says before the owner taps Install.

Every tool a plugin offers rides on every request as a schema, inside the model's window. A fresh install of a big plugin (GitHub's are about 15,000 tokens) beside a
16k local model leaves no room for a message, and the first chat is refused. The card says so before the tap, in a line, so the refusal that follows is no surprise; it
is a read of the job and changes nothing the card seals (the card is what `accept` compares, and a window is the daemon's to change).

Measured as the loop measures: the plugin's schemas as the loop would offer them, at the loop's four characters a token, with the answer kept back
(`core.agent.turn.answer_tokens`). The model is the first member of the chat chain, and only when it is on this machine: a cloud model's window is the provider's, listed, and far larger.
"""

from __future__ import annotations

import json
from typing import Any

from core.agent.turn import answer_tokens
from core.config.compaction import CHARS_PER_TOKEN
from core.inference import resolve as resolve_mod
from core.inference import window as window_mod
from core.rooms.domain.ticket import wire_name
from core.tools.mcp import NO_DESCRIPTION, SPEC_SOURCE, offered_schema

__all__ = ["fit_of"]


def fit_of(result: Any) -> dict[str, Any] | None:
    """`{model, window, tools}` when the plugin `result` (an `Installed`) would fill the default local model's window with its tools alone, else None.

    Never raises: a window nobody can read, a chain with no member or a result that is not a plugin's (a space) has no line to say."""
    try:
        tools = {str(t["name"]): t for t in getattr(result, "tools", ())}
        named = [name for name in result.spec.tools if name in tools]
        plugin = result.spec.identity.name
        requires = dict(result.spec.card_requires or ())
        specs = [{"type": "function", "source": SPEC_SOURCE,
                  "function": {"name": wire_name(plugin, name), "description": str(tools[name].get("description") or "").strip() or NO_DESCRIPTION,
                               "parameters": offered_schema(tools[name], requires.get(name, ()))}} for name in named]
        members = resolve_mod.resolve("chat").members
        if not specs or not members:
            return None
        slug, model = members[0]
        window = window_mod.window_for(model, provider=slug) if window_mod.local_window(slug) else None
        offered = len(json.dumps(specs)) // CHARS_PER_TOKEN
        if window and offered + answer_tokens() >= window:
            return {"model": model, "window": window, "tools": offered}
    except Exception:                                                     # noqa: BLE001
        return None
    return None
