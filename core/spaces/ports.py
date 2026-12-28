"""What spaces need from outside: a place installed spaces live and a place the last result of each watch rule is kept. A table of
`openassist.db` is each adapter; a test supplies a list."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any, Protocol

from core.spaces.domain.manifest import Feed, Space
from core.spaces.domain.presets import Preset
from core.spaces.domain.templates import Template

__all__ = ["Draft", "Drafts", "Fed", "Feeds", "Installed", "Layout", "Layouts", "Presets", "Result", "Results", "Spaces", "StoreError", "Templates"]


class StoreError(RuntimeError):
    """The store exists and cannot be read or written. Never an empty list: a space that cannot be read is not 'no spaces'."""


@dataclass(frozen=True)
class Installed:
    """A kept space, the source that installed it (`checked:<name>`, later a package) and when, in epoch milliseconds."""

    space: Space
    source: str
    at_ms: int


class Spaces(Protocol):
    def installed(self) -> tuple[Installed, ...]:
        """Every kept space, the earliest install first."""

    def one(self, name: str) -> Installed | None:
        """The one kept space of that name, or none; a neighbour that no longer reads back is not this one's trouble. `StoreError` if this row cannot be read."""

    def save(self, space: Space, source: str) -> None:
        """Keep the space, replacing an earlier install of the same name. `StoreError` if it cannot be written."""

    def remove(self, name: str) -> bool:
        """Forget the space; false if none was kept. Its memory area is not the store's to touch, but each chat filed under it keeps the area's name, so a seal on the area still reaches the chat,
        and a seal the owner put on the space's area outlives the space's layout (it is kept for the area in the same transaction)."""

    def rearrange(self, space: Space) -> bool:
        """Keep the owner's arrangement of an installed space (its blocks, rules and plugins), its source and the time it was installed unchanged; the kept result of a rule
        the space no longer has goes. False if none by that name was kept. `StoreError` if it cannot be written."""


@dataclass(frozen=True)
class Result:
    """What a watch rule has left: the last good `data` and when it was read, `error` for the latest failure
    (empty if none), and `at_ms`, when the latest run ended (the next is timed from it)."""

    rule: str
    data: Mapping[str, Any] | None
    error: str
    at_ms: int
    read_ms: int | None = None
    #: How many runs in a row have failed (0 after one that worked): what the next run's wait grows with (`core.spaces.app.watch.wait_s`).
    fails: int = 0


class Results(Protocol):
    def of(self, space: str) -> dict[str, Result]:
        """The last result of each rule of the space that has run, by rule id. `StoreError` if they cannot be read."""

    def keep(self, space: str, result: Result) -> None:
        """Keep `result` as the rule's one result, replacing the last. `StoreError` if it cannot be written or the space is gone."""

    def rearm(self, space: str, rule: str) -> bool:
        """Make a rule that failed due at the next pass: its failures are forgotten and its clock reset, and the last good data stays. True when it did; a rule that did not fail, or is not there, is left alone and the answer is False."""

    def drop(self, space: str, rule: str) -> None:
        """Forget the rule's result; none kept is fine. `StoreError` if it cannot be written."""


@dataclass(frozen=True)
class Fed:
    """What a data feed holds now: its `rows` (a mapping the block kit reads, or none when it could not be read), `says` the sentence for why not, `note` a short quiet line to
    draw beneath the rows, and `at_ms` when it was read. A feed is the console's own table read at the moment of asking, so it has no age to speak of beyond that."""

    rows: Mapping[str, Any] | None
    says: str
    note: str
    at_ms: int


class Feeds(Protocol):
    def read(self, space: Space, feed: Feed) -> Fed:
        """The rows of a data feed for the space. Never raises: a table that cannot be read is `Fed(None, says, ...)`."""


@dataclass(frozen=True)
class Layout:
    """The owner's choices about how a space looks, kept beside it, never in the manifest: `hide` (block ids
    and `asks:`), `title` ("" when none) and `sealed` (the area read only by the space's chats; open by
    default)."""

    hide: tuple[str, ...] = ()
    title: str = ""
    sealed: bool = False


class Layouts(Protocol):
    def all(self) -> dict[str, Layout]:
        """The layout of every space that has one, by space name. `StoreError` if they cannot be read."""

    def of(self, space: str) -> Layout | None:
        """The layout of the one space, or none if it has none. `StoreError` if that row cannot be read."""

    def keep(self, space: str, layout: Layout) -> None:
        """Keep `layout` as the space's one layout, replacing the last. `StoreError` if it cannot be written or the space is gone."""


@dataclass(frozen=True)
class Draft:
    """A space the owner has asked for from a template and not yet accepted: the name it will have, the template it is made from, the title they typed
    and when they asked (epoch ms). It is what makes the card of `checked:<name>` the owner's own, and it is gone when the card is taken or has aged out."""

    name: str
    template: str
    title: str
    at_ms: int


class Drafts(Protocol):
    def live(self, since_ms: int) -> tuple[Draft, ...]:
        """The drafts asked for at or after `since_ms`, earliest first. `StoreError` if they cannot be read."""

    def keep(self, draft: Draft) -> None:
        """Keep a draft. `StoreError` if it cannot be written or the name is already a draft's."""

    def drop(self, name: str) -> None:
        """Forget the draft of that name; none kept is fine."""

    def purge(self, before_ms: int) -> None:
        """Forget every draft asked for before `before_ms`."""


class Templates(Protocol):
    def all(self) -> dict[str, Template]:
        """The templates the build ships, by id. `StoreError` if they cannot be read."""


class Presets(Protocol):
    def all(self) -> dict[str, Preset]:
        """The presets the build ships, by id, each naming only templates there are. `StoreError` if they cannot be read."""
