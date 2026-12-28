"""The `io.openassist/space.json` manifest: what a space arranges, parsed closed.

A space is data and runs no code. Unknown keys are refused at every level, sizes are capped, and a refusal
names the field, never the value (it may hold a secret). A block is one of the closed kit (`Kind`); a watch
rule names a tool and a clock. Whether the tool is a read at Allow is the runner's check: a position is the
owner's.
"""

from __future__ import annotations

import json
import math
from collections.abc import Mapping
from dataclasses import dataclass
from enum import StrEnum
from typing import Any

from core.util.fields import exact as _exact, text as _text

__all__ = ["AREA", "DATA_FEEDS", "FILE_FEEDS", "HUES", "TITLE_CHARS", "App", "Block", "Entry", "Feed", "Kind", "Space", "Waits", "Watch", "parse", "parse_entry"]

#: A space's and a watch rule's name; the sentinel's audit traces a rule's read as `space-watch:<space>:<rule>`.
NAME = r"[a-z0-9][a-z0-9-]{0,63}"
AREA = r"[a-z][a-z0-9-]{0,31}"
#: An icon is a name the UI draws from its own set, never a path or markup.
ICON = r"[a-z][a-z0-9-]{0,31}"
#: A hue is one of the six series tokens (`--c1` to `--c6`), so a space's tint is a colour with a name; a manifest never carries a colour of its own.
HUES = ("c1", "c2", "c3", "c4", "c5", "c6")
#: A suggested plugin, by the source it installs from (`docs/specs/plugins.md`): a name on the checked list, or an exact registry name.
SOURCE = r"checked:[a-z0-9][a-z0-9-]{0,63}|registry:[a-z0-9][a-z0-9.-]{0,127}/[A-Za-z0-9][A-Za-z0-9._-]{0,63}"
TOOL = r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,127}"
COLUMN = r"[A-Za-z0-9_][A-Za-z0-9_.-]{0,63}"
EVERY = r"[1-9][0-9]{0,2}[mh]"
#: Where a linked app's button goes: an http or https address with no login, query or fragment in it.
OPEN = r"https?://[A-Za-z0-9][A-Za-z0-9.-]{0,200}(?::[0-9]{1,5})?(?:/[A-Za-z0-9._~/-]{0,200})?"
#: How often a rule may run, in seconds: a space is a glance, not a poll.
EVERY_S = (300, 86_400)
TITLE_CHARS, ASK_CHARS, WAITS_CHARS = 40, 140, 200
#: Ceilings that keep one manifest under 64 KiB, which `tests/spaces/test_manifest.py` holds a full one to.
MAX_PLUGINS, MAX_WATCH, MAX_BLOCKS, MAX_ASKS, MAX_COLUMNS = 12, 16, 12, 8, 12
MAX_ARGS_BYTES, MAX_ARGS_DEPTH = 2048, 4


class Kind(StrEnum):
    """The closed kit. A fifth kind is a release, never a package's word."""

    LIST = "list"
    TABLE = "table"
    STATS = "stats"
    STATUS = "status"


class Feed(StrEnum):
    """A block's console-held source; the closed list is a release's, never a package's. A data feed
    (`DATA_FEEDS`) is rows; a file feed (`FILE_FEEDS`) is drawn by the page from `core.fileindex`."""

    CHATS = "chats"
    MEMORY = "memory"
    TASKS = "tasks"
    FILES_ASK = "files-ask"
    FILES_FOLDERS = "files-folders"
    FILES_TYPES = "files-types"
    FILES_NEVER = "files-never"
    FILES_ATTENTION = "files-attention"
    FILES_RECENT = "files-recent"


DATA_FEEDS = frozenset({Feed.CHATS, Feed.MEMORY, Feed.TASKS})
FILE_FEEDS = frozenset(set(Feed) - DATA_FEEDS)


@dataclass(frozen=True)
class Watch:
    """A read the console makes on a clock and keeps the last result of. `plugin` is the installed plugin's name."""

    id: str
    plugin: str
    tool: str
    args: Mapping[str, Any]
    every: str

    @property
    def every_s(self) -> int:
        return int(self.every[:-1]) * (60 if self.every[-1] == "m" else 3600)


@dataclass(frozen=True)
class Waits:
    """What a block that cannot be filled yet is waiting on, in the build's own words: `on` names it (a plugin, a feature) and `says` is the sentence the block
    shows in place of data. A waiting block reads nothing and runs nothing; when its source exists the template names a rule or a feed instead."""

    on: str
    says: str


@dataclass(frozen=True)
class App:
    """A linked app: a service the owner runs that cannot be shown inside this page (it refuses to be framed), so the block names it and links out to it. `open` is where the
    link goes, shown beside the button as the address it opens; `says` is the line under it. The block reads nothing: the app's live tiles are blocks of rules beside it."""

    name: str
    open: str
    says: str


@dataclass(frozen=True)
class Block:
    """One block of a space, from exactly one source: a watch rule (`reads`), a data `feed`, a file feed or a
    `waits`. `today` adds it to Today; `title` is optional (the id says it)."""

    id: str
    kind: Kind | None
    reads: str
    columns: tuple[str, ...]
    today: bool = False
    feed: Feed | None = None
    title: str = ""
    waits: Waits | None = None
    app: App | None = None

    def to_dict(self) -> dict[str, Any]:
        """The block in its canonical spelling. A block of a rule is spelled as it always was, so a manifest that has no other kind keeps the digest it had."""
        body: dict[str, Any] = {"id": self.id}
        if self.waits is not None:
            body["waits"] = {"on": self.waits.on, "says": self.waits.says}
        elif self.app is not None:
            body["app"] = {"name": self.app.name, "open": self.app.open, "says": self.app.says}
        elif self.feed is not None:
            body["feed"] = self.feed.value
        else:
            body["from"] = self.reads
        if self.kind is not None:
            body["kind"] = self.kind.value
        if self.columns:
            body["columns"] = list(self.columns)
        body["today"] = self.today
        if self.title:
            body["title"] = self.title
        return body


@dataclass(frozen=True)
class Space:
    name: str
    title: str
    icon: str
    area: str
    plugins: tuple[str, ...] = ()
    watch: tuple[Watch, ...] = ()
    blocks: tuple[Block, ...] = ()
    asks: tuple[str, ...] = ()
    #: The tint of the space's tile (one of `HUES`) and the name of the template it was made from; either may be empty.
    hue: str = ""
    template: str = ""
    #: The plugin whose folders this space indexes and searches (`core.fileindex`), or empty: a space that reads no folders.
    files: str = ""

    def to_dict(self) -> dict[str, Any]:
        """The manifest in its canonical spelling, which `parse` reads back to an equal space. `hue`, `template` and `files` are written only when set, so a
        manifest that has neither keeps the digest it always had."""
        body: dict[str, Any] = {
            "name": self.name, "title": self.title, "icon": self.icon, "memory": {"area": self.area}, "plugins": list(self.plugins),
            "watch": [{"id": w.id, "plugin": w.plugin, "tool": w.tool, "args": dict(w.args), "every": w.every} for w in self.watch],
            "blocks": [b.to_dict() for b in self.blocks],
            "asks": list(self.asks)}
        if self.hue:
            body["hue"] = self.hue
        if self.template:
            body["template"] = self.template
        if self.files:
            body["files"] = self.files
        return body


def _no(where: str, why: str) -> ValueError:
    return ValueError(f"{where}: {why}")


def _line(value: object, limit: int, where: str) -> str:
    if isinstance(value, str) and 0 < len(value) <= limit and value.isprintable() and value == value.strip():
        return value
    raise _no(where, f"not one printable line of at most {limit} characters")


def _list(raw: object, where: str, limit: int) -> list[Any]:
    if not isinstance(raw, list):
        raise _no(where, "not a list")
    if len(raw) > limit:
        raise _no(where, f"at most {limit}")
    return raw


def _each(raw: object, pattern: str, where: str, limit: int) -> tuple[str, ...]:
    found = tuple(_text(v, pattern, where) for v in _list(raw, where, limit))
    if len(set(found)) != len(found):
        raise _no(where, "repeats an entry")
    return found


def _printable(text: str, where: str, what: str) -> None:
    if not text.isprintable():
        raise _no(where, f"{what} holds a character that does not print (a control, a line break, a bidirectional or zero-width mark)")


def _json(value: object, where: str, depth: int = 0) -> None:
    """Plain JSON, finite, shallow and printable: tool arguments. Each string and key is one printable line,
    since a bidi override or zero-width character would make the card differ from what is sent."""
    if depth > MAX_ARGS_DEPTH:
        raise _no(where, f"nested deeper than {MAX_ARGS_DEPTH}")
    if isinstance(value, float) and not math.isfinite(value):
        raise _no(where, "a number that is not finite")
    if isinstance(value, list):
        for item in value:
            _json(item, where, depth + 1)
    elif isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise _no(where, "a key that is not a string")
            _printable(key, where, "a key")
            _json(item, where, depth + 1)
    elif isinstance(value, str):
        _printable(value, where, "a string")
    elif value is not None and not isinstance(value, (bool, int, float)):
        raise _no(where, "not JSON")


def _args(raw: object) -> Mapping[str, Any]:
    if not isinstance(raw, dict):
        raise _no("watch.args", "not an object")
    _json(raw, "watch.args")
    if len(json.dumps(raw)) > MAX_ARGS_BYTES:
        raise _no("watch.args", f"over {MAX_ARGS_BYTES} bytes")
    return raw


def _watch(raw: object) -> Watch:
    body = _exact(raw, ("id", "plugin", "tool", "args", "every"), "watch")
    every = _text(body["every"], EVERY, "watch.every")
    watch = Watch(_text(body["id"], NAME, "watch.id"), _text(body["plugin"], NAME, "watch.plugin"),
                  _text(body["tool"], TOOL, "watch.tool"), _args(body["args"]), every)
    if not EVERY_S[0] <= watch.every_s <= EVERY_S[1]:
        raise _no("watch.every", "between 5m and 24h")
    return watch


def _today(body: Mapping[str, Any]) -> bool:
    today = body.get("today", False)
    if not isinstance(today, bool):
        raise _no("blocks.today", "not true or false")
    return today


def _kind(value: object) -> Kind:
    if not isinstance(value, str) or value not in tuple(Kind):
        raise _no("blocks.kind", f"not one of {', '.join(Kind)}")
    return Kind(value)


def _columns(value: object) -> tuple[str, ...]:
    columns = _each(value, COLUMN, "blocks.columns", MAX_COLUMNS)
    if not columns:
        raise _no("blocks.columns", "names no key")
    return columns


def _title(body: Mapping[str, Any]) -> str:
    return _line(body["title"], TITLE_CHARS, "blocks.title") if "title" in body else ""


def _waits(raw: object) -> Waits:
    body = _exact(raw, ("on", "says"), "blocks.waits")
    return Waits(_line(body["on"], TITLE_CHARS, "blocks.waits.on"), _line(body["says"], WAITS_CHARS, "blocks.waits.says"))


def _app(raw: object) -> App:
    body = _exact(raw, ("name", "open", "says"), "blocks.app")
    return App(_line(body["name"], TITLE_CHARS, "blocks.app.name"), _text(body["open"], OPEN, "blocks.app.open"), _line(body["says"], WAITS_CHARS, "blocks.app.says"))


def _block(raw: object, watched: set[str]) -> Block:
    """A block is one of four families, told by the key that names its source: `feed` (the console's own), `waits` (nothing to draw yet), `app` (a link out to a service
    that cannot be framed), else `from` (a watch rule of this space). Each family is parsed closed by itself."""
    if isinstance(raw, Mapping) and "feed" in raw:
        body = _exact(raw, ("id", "feed"), "blocks", optional=("kind", "columns", "today", "title"))
        feed = body["feed"]
        if not isinstance(feed, str) or feed not in tuple(Feed):
            raise _no("blocks.feed", f"not one of {', '.join(Feed)}")
        if Feed(feed) in DATA_FEEDS:
            if "kind" not in body or "columns" not in body:
                raise _no("blocks", "a feed of rows has a kind and the columns it draws")
            return Block(_text(body["id"], NAME, "blocks.id"), _kind(body["kind"]), "", _columns(body["columns"]), _today(body), Feed(feed), _title(body))
        if "kind" in body or "columns" in body:
            raise _no("blocks", "a feed of files is drawn by the page and takes neither a kind nor columns")
        return Block(_text(body["id"], NAME, "blocks.id"), None, "", (), _today(body), Feed(feed), _title(body))
    if isinstance(raw, Mapping) and "waits" in raw:
        body = _exact(raw, ("id", "waits"), "blocks", optional=("kind", "today", "title"))
        kind = _kind(body["kind"]) if "kind" in body else None
        return Block(_text(body["id"], NAME, "blocks.id"), kind, "", (), _today(body), None, _title(body), _waits(body["waits"]))
    if isinstance(raw, Mapping) and "app" in raw:
        body = _exact(raw, ("id", "app"), "blocks", optional=("today", "title"))
        return Block(_text(body["id"], NAME, "blocks.id"), None, "", (), _today(body), None, _title(body), None, _app(body["app"]))
    body = _exact(raw, ("id", "kind", "from", "columns"), "blocks", optional=("today", "title"))
    kind = _kind(body["kind"])
    reads = _text(body["from"], NAME, "blocks.from")
    if reads not in watched:
        raise _no("blocks.from", "names no watch rule of this space")
    return Block(_text(body["id"], NAME, "blocks.id"), kind, reads, _columns(body["columns"]), _today(body), None, _title(body))


def _unique(ids: list[str], where: str) -> None:
    if len(set(ids)) != len(ids):
        raise _no(where, "two with one id")


def parse(raw: object) -> Space:
    """The space `raw` (the manifest, as JSON read it) describes, or a `ValueError` naming the field it refused."""
    body = _exact(raw, ("name", "title", "icon", "memory"), "space", optional=("plugins", "watch", "blocks", "asks", "hue", "template", "files"))
    memory = _exact(body["memory"], ("area",), "memory")
    watch = tuple(_watch(row) for row in _list(body.get("watch", []), "watch", MAX_WATCH))
    _unique([w.id for w in watch], "watch")
    blocks = tuple(_block(row, {w.id for w in watch}) for row in _list(body.get("blocks", []), "blocks", MAX_BLOCKS))
    _unique([b.id for b in blocks], "blocks")
    asks = tuple(_line(ask, ASK_CHARS, "asks") for ask in _list(body.get("asks", []), "asks", MAX_ASKS))
    files = _text(body["files"], NAME, "files") if "files" in body else ""
    if not files and any(b.feed in FILE_FEEDS for b in blocks):
        raise _no("blocks.feed", "a feed of files needs the space to read folders (files)")
    hue = body.get("hue", "")
    if hue != "" and hue not in HUES:
        raise _no("hue", f"not one of {', '.join(HUES)}")
    template = _line(body["template"], TITLE_CHARS, "template") if "template" in body else ""
    return Space(
        _text(body["name"], NAME, "name"), _line(body["title"], TITLE_CHARS, "title"), _text(body["icon"], ICON, "icon"),
        _text(memory["area"], AREA, "memory.area"), _each(body.get("plugins", []), SOURCE, "plugins", MAX_PLUGINS), watch, blocks, asks, hue, template, files)


@dataclass(frozen=True)
class Entry:
    """A space of the checked list (`docs/specs/spaces.md`): one the build vouches for, installed as `checked:<name>`. Its name is its space's."""

    name: str
    space: Space


def parse_entry(raw: object) -> Entry:
    """The entry `raw` (`{"name", "space"}`) describes: the space parsed closed, and the entry named as the space is, since the name is what
    `checked:` installs it by and what its row, its memory area's owner and its removal are kept under."""
    body = _exact(raw, ("name", "space"), "entry")
    name, space = _text(body["name"], NAME, "entry.name"), parse(body["space"])
    if space.name != name:
        raise _no("entry.name", "is not the name of its space")
    return Entry(name, space)
