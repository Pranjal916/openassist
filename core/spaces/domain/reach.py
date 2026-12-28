"""Which plugins a chat sees: its space's, those no space names, and those set for every chat (`everywhere`).

Another space's plugin is never in a run's first list or pinned; `tool_search` lists it marked
(`core.tools.mcp.Attached.defer`) and a call asks the owner first (`core.agent.spacehold`). A run with no
conversation is a chat in no space; a scheduled task keeps every plugin (`core.agent.context.sources.reach_of_run`).
The agent's offer and `GET /chat-plugins` both ask `Reach`, so a page never says what the run would not offer.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field

__all__ = ["Reach", "reach_of"]


@dataclass(frozen=True)
class Reach:
    """What one chat sees. `space` is the chat's space (None: a chat in no space), `homes` each plugin source a space names with the names of the spaces
    naming it, `titles` each space's title by name, `everywhere` the sources the owner set for every chat."""

    space: str | None
    homes: Mapping[str, tuple[str, ...]] = field(default_factory=dict)
    titles: Mapping[str, str] = field(default_factory=dict)
    everywhere: frozenset[str] = frozenset()

    def here(self, source: str) -> bool:
        """Whether a chat of this reach sees the plugin of `source`: no space names it, the owner set it for every chat, or the chat's space names it."""
        homes = self.homes.get(source, ())
        return not homes or source in self.everywhere or self.space in homes

    def own(self, source: str) -> bool:
        """Whether the chat's own space names the plugin (the run sends such a plugin's tools whole, `core.tools.mcp.attach(direct=...)`)."""
        return self.space is not None and self.space in self.homes.get(source, ())

    def every_chat(self, source: str) -> bool:
        """Whether every chat sees the plugin: no space names it, or the owner set it so."""
        return not self.homes.get(source) or source in self.everywhere

    def away(self, source: str) -> tuple[str, ...]:
        """The titles of the spaces that hold the plugin, when this chat does not see it; empty when it does."""
        return () if self.here(source) else tuple(self.title_of(name) for name in self.homes[source])

    def title_of(self, space: str | None) -> str:
        """A space's title, its name when it has none; empty for no space."""
        return "" if space is None else self.titles.get(space) or space


def reach_of(space: str | None, spaces: Iterable[tuple[str, str, Iterable[str]]], everywhere: Iterable[str] = ()) -> Reach:
    """The reach of a chat in `space`, from each installed space's `(name, title, plugin sources)` and the sources the owner set for every chat."""
    homes: dict[str, list[str]] = {}
    titles: dict[str, str] = {}
    for name, title, sources in spaces:
        titles[name] = title or name
        for source in sources:
            if name not in homes.setdefault(source, []):
                homes[source].append(name)
    return Reach(space, {source: tuple(sorted(names)) for source, names in homes.items()}, titles, frozenset(everywhere))
