"""What the index needs from outside: the folders a plugin was given, the plugin's read tools, and a place to keep what it knows. The domain's shapes only."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Protocol

from core.fileindex.domain.model import Folder, Kind, State

__all__ = ["Files", "FolderRow", "Folders", "Hit", "Index", "Listing", "Pending", "PluginReads", "ReadAnswer", "ReadStanding", "Reading",
           "StoreError", "Recent", "Counts"]


class StoreError(Exception):
    """The index or the plugin's folders could not be read or written. Said as it is: never an empty index."""


@dataclass(frozen=True)
class Listing:
    """What a listing of one folder answered: the relative paths of its files, or `says` why it was not read (and `files` is None)."""

    files: tuple[str, ...] | None
    says: str = ""


@dataclass(frozen=True)
class Reading:
    """What reading some files answered: each path's text (None for one the answer did not hold), or `says` why nothing was read."""

    texts: dict[str, str | None] | None
    says: str = ""


class Files(Protocol):
    """The plugin's read tools, called on the scheduler's clock. Each is a read at Allow or it is not called (`core.plugins.ports.Reads.standing`)."""

    def standing(self, tool: str) -> str:
        """"" when the tool may be read now, else the sentence for why not. Never raises."""

    def tree(self, room_path: str, patterns: Sequence[str]) -> Listing:
        """The files under `room_path`, never one under an excluded name. Never raises."""

    def read(self, paths: Sequence[str]) -> Reading:
        """The text of each file, at their room paths. Never raises."""


class ReadStanding(Protocol):
    """Whether a plugin's read tool may be read now: `on`, or off with `says`, the sentence for the owner."""

    @property
    def on(self) -> bool: ...

    @property
    def says(self) -> str: ...


class ReadAnswer(Protocol):
    """What one unattended read answered: its structured content, or `None` and `says`, the sentence for why not."""

    @property
    def data(self) -> Mapping[str, Any] | None: ...

    @property
    def says(self) -> str: ...


class PluginReads(Protocol):
    """A plugin's read tools as the index calls them (`WatchReads` in production), so the index imports no plugin module."""

    def standing(self, plugin: str, tool: str) -> ReadStanding:
        """Whether the tool may be read now. Never raises."""

    def read(self, plugin: str, tool: str, args: Mapping[str, Any], *, on_behalf: str) -> ReadAnswer:
        """Call the tool once with `args`. Never raises: any failure, a refusal included, is an answer with no data and its `says`."""


class Folders(Protocol):
    def given(self, plugin: str) -> tuple[Folder, ...]:
        """The folders the plugin is given now, as its settings say. `StoreError` if they cannot be read."""


@dataclass(frozen=True)
class FolderRow:
    folder: Folder
    tree_ms: int | None
    says: str
    files: int
    done: int


@dataclass(frozen=True)
class Pending:
    """A file to read: where it stands in the room (`path`), its id and how many times its read failed."""

    id: int
    path: str
    attempts: int


@dataclass(frozen=True)
class Hit:
    id: int
    folder: str
    rel: str
    name: str
    kind: Kind
    state: State
    snippet: str


@dataclass(frozen=True)
class Recent:
    folder: str
    rel: str
    what: str
    at_ms: int


@dataclass(frozen=True)
class Counts:
    by_kind: dict[str, int]
    skipped: tuple[tuple[str, str, str], ...]


class Index(Protocol):
    """The index's own store. Everything but `own_patterns` is derived from the plugin and rebuilt from it."""

    def sync(self, plugin: str, folders: Sequence[Folder]) -> None: ...

    def folders(self, plugin: str) -> list[FolderRow]: ...

    def due_tree(self, plugin: str, before_ms: int) -> Folder | None: ...

    def put_tree(self, folder: Folder, rels: Sequence[str], now_ms: int) -> None: ...

    def tree_failed(self, folder: Folder, says: str, now_ms: int) -> None: ...

    def pending(self, plugin: str, reread_before_ms: int, limit: int) -> list[Pending]: ...

    def put_text(self, file_id: int, text: str, now_ms: int) -> None: ...

    def put_failure(self, file_id: int, says: str, give_up: bool) -> None: ...

    def search(self, plugin: str, terms: Sequence[str], limit: int) -> list[Hit]: ...

    def counts(self, plugin: str) -> Counts: ...

    def recent(self, plugin: str, limit: int) -> list[Recent]: ...

    def own_patterns(self) -> list[str]: ...

    def set_own_patterns(self, patterns: Sequence[str]) -> None: ...
