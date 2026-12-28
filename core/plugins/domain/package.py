"""An Agent Plugin package as an install reads it, before any image is built or file written.

The input is the tarball's files, `{path: bytes}`, already checked against the sha256 (`tarball.py`). Read:
`plugin.json`, `mcp.json` (servers), `io.openassist/permissions.json` (the block), `io.openassist/space.json`
(via the caller's parser) and the skill folder names. Nothing runs. Agent Plugins 1.0 parts a room cannot use
(`scripts/`, `commands/`, `agents/`, `hooks/`) are dropped and listed (`not_loaded`).

Parsed closed: unknown keys, files or names refuse, every size has a ceiling, a refusal names the field and
never the value. `{{account}}` is refused in a package (the owner's mailbox is not a third party's). A space
package with no `mcp.json` has no servers and tier `low`.
"""

from __future__ import annotations

import json
import math
import unicodedata
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from typing import Any, Generic, TypeVar

from core.plugins.domain import block as permissions
from core.plugins.domain import launch as mcp
from core.plugins.domain.block import Block
from core.plugins.domain.describe import first_line
from core.plugins.domain.fields import exact, text, texts
from core.workload.spec import NAME
from core.plugins.domain.launch import Launch
from core.plugins.domain.workload_spec import VERSION, Tier

__all__ = ["AUTHOR_KEYS", "BLOCK", "DESCRIPTION_CHARS", "LICENSE", "LINE", "MANIFEST_KEYS", "MAX_DOCUMENT", "MAX_FILES", "MAX_KEYWORDS", "MAX_SERVERS", "MAX_SKILLS",
           "UNUSED", "URL", "Package", "Skill", "SpaceParser", "parse"]

T = TypeVar("T")
#: The space parser `parse` is handed for `space.json` (`ValueError` refuses); generic, so the space keeps its type.
S = TypeVar("S")
SpaceParser = Callable[[object], S]

MAX_DOCUMENT = 64 * 1024
MAX_FILES = 512
MAX_SKILLS = 16
#: The bridge has this many rooms for every plugin together (`docs/specs/plugins.md`): a package of more could never run whole.
MAX_SERVERS = 8
MAX_KEYWORDS = 20

ACCOUNT = "{{account}}"
BLOCK = "io.openassist/permissions.json"
_MANIFEST, _SERVERS, _SPACE = "plugin.json", "mcp.json", "io.openassist/space.json"
#: A path is printable: no control, bidi, separator, zero-width or soft-hyphen characters, no lone surrogate,
#: no backslash, no empty or dot segment.
_BAD = r"\x00-\x1f\x7f-\x9f\xad\u061c\u200b-\u200f\u2028\u2029\u202a-\u202e\u2060\u2066-\u2069\ufeff\ud800-\udfff\\/"
_PATH = rf"(?=.{{1,512}}$)[^{_BAD}]+(?:/[^{_BAD}]+)*"
#: Folders Agent Plugins 1.0 defines and a room has no use for: they are not read, and a package that has one says so.
UNUSED = ("commands", "agents", "hooks")
#: `plugin.json` field forms (one line, https address, SPDX licence), held to `contracts/plugin.schema.json`.
LINE = r"[^\x00-\x1f\x7f]{1,200}"
#: `URL`'s class is Python's `\s` and the controls written out, so the schema's ECMA reading of it is the same set.
URL = r"https://[^\x00-\x20\x7f\x85\xa0\u1680\u2000-\u200a\u2028\u2029\u202f\u205f\u3000]{1,200}"
LICENSE = r"[A-Za-z0-9.+() -]{1,64}"
DESCRIPTION_CHARS = 1000
#: The keys a manifest may hold beside `name`, and an `author`'s beside its `name`.
MANIFEST_KEYS = ("version", "description", "author", "homepage", "repository", "license", "keywords", *UNUSED)
AUTHOR_KEYS = ("email", "url")


@dataclass(frozen=True)
class Skill:
    """A folder of `skills/`. `loaded` is false when it carries `scripts/`, which the card lists and the install never copies."""

    name: str
    loaded: bool


@dataclass(frozen=True)
class Package(Generic[S]):
    name: str
    #: `plugin.json`'s, or empty when it names none.
    version: str
    #: The first printable line of the manifest's description, or empty.
    description: str
    #: One per server of `mcp.json`, in name order; none for a space-only package.
    launches: tuple[Launch, ...]
    #: The block, which names exactly the servers of `launches`; none when there are none.
    block: Block | None
    skills: tuple[Skill, ...]
    #: What the space parser made of `io.openassist/space.json`, or none when the package has no space.
    space: S | None = None
    #: What the package brings that is not loaded, for the card to list: `commands`, `agents`, `hooks`, from the manifest or a folder.
    not_loaded: tuple[str, ...] = ()

    @property
    def rooms(self) -> tuple[str, ...]:
        """Each server's room name, `<plugin>-<server>`; ambiguous across plugins, so an install refuses a taken name."""
        return tuple(f"{self.name}-{started.server}" for started in self.launches)

    @property
    def fixed_tier(self) -> Tier | None:
        """`low` for a package with no server (nothing to score); else scored. An unvouched source holds it at high, which outranks this."""
        return None if self.launches else Tier.LOW


def _no_duplicates(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("a key is repeated")
    return found


def _no_constant(_: str) -> Any:
    raise ValueError("a constant JSON does not have")


def _finite(number: str) -> float:
    """A number JSON writes that is not finite (`1e999` decodes to infinity) is no number a document may hold."""
    found = float(number)
    if not math.isfinite(found):
        raise ValueError("a number that is not finite")
    return found


def _read(files: Mapping[str, bytes], path: str, parse_document: Callable[[object], T]) -> T:
    """The file as JSON (UTF-8, under the ceiling, no repeated key, no `NaN`) through `parse_document`, whose refusal is prefixed with the file."""
    try:
        if len(files[path]) > MAX_DOCUMENT:
            raise ValueError(f"over {MAX_DOCUMENT} bytes")
        try:
            raw = json.loads(files[path].decode("utf-8"), object_pairs_hook=_no_duplicates, parse_constant=_no_constant, parse_float=_finite)
        except (ValueError, RecursionError):
            raise ValueError("not JSON this parser reads") from None
        return parse_document(raw)
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from None


def _paths(files: Mapping[str, bytes]) -> None:
    if len(files) > MAX_FILES:
        raise ValueError(f"package: more than {MAX_FILES} files")
    composed: dict[str, str] = {}
    for path in files:
        text(path, _PATH, "package path")
        if any(part in (".", "..") for part in path.split("/")):
            raise ValueError("package path: a dot segment")
        # One name on a filesystem that folds case or composes letters (macOS, Windows) is two here: `Skills/` and `skills/`, `é` and `e` + `´`.
        if composed.setdefault(unicodedata.normalize("NFC", path).casefold(), path) != path:
            raise ValueError("package path: two paths that differ only in case or in how a letter is composed")
    if {"/".join(parts[:i]) for parts in (path.split("/") for path in files) for i in range(1, len(parts))} & files.keys():
        raise ValueError("package path: a path is both a file and a folder")
    if [p for p in files if p.startswith("io.openassist/") and p not in (BLOCK, _SPACE)]:
        raise ValueError("io.openassist: holds permissions.json and space.json and no other file")


def _manifest(raw: object) -> tuple[str, str, str, tuple[str, ...]]:
    """The name, version, description and which of `UNUSED` it names; other 1.0 fields are checked and dropped."""
    body = exact(raw, ("name",), "manifest", optional=MANIFEST_KEYS)
    for key, pattern in (("homepage", URL), ("repository", URL), ("license", LICENSE)):
        if key in body:
            text(body[key], pattern, key)
    if "author" in body:
        for value in exact(body["author"], ("name",), "author", optional=AUTHOR_KEYS).values():
            text(value, LINE, "author")
    if "keywords" in body and len(texts(body["keywords"], LINE, "keywords")) > MAX_KEYWORDS:
        raise ValueError(f"keywords: at most {MAX_KEYWORDS}")
    return (permissions.check_name(body["name"]), text(body["version"], VERSION, "version") if "version" in body else "",
            first_line({"description": text(body["description"], rf".{{1,{DESCRIPTION_CHARS}}}", "description")}) if "description" in body else "",
            tuple(key for key in UNUSED if key in body))


def _launches(files: Mapping[str, bytes], plugin: str) -> tuple[Launch, ...]:
    if _SERVERS not in files:
        return ()
    launches = _read(files, _SERVERS, mcp.parse)
    if len(launches) > MAX_SERVERS:
        raise ValueError(f"{_SERVERS}: more than {MAX_SERVERS} servers")
    for started in launches:
        text(f"{plugin}-{started.server}", NAME, "mcpServers (a room is <plugin>-<server>)")
        if any(ACCOUNT in value for _, value in started.env):
            raise ValueError(f"{_SERVERS}: {ACCOUNT} is the checked list's placeholder, never a package's")
    return launches


def _block(files: Mapping[str, bytes], launches: tuple[Launch, ...]) -> Block | None:
    if (BLOCK in files) != bool(launches):
        raise ValueError(f"{BLOCK}: a package has one block exactly when it has servers, for the image of each")
    if not launches:
        return None
    block = _read(files, BLOCK, permissions.parse)
    if {s.name for s in block.servers} != {started.server for started in launches}:
        raise ValueError(f"{BLOCK}: one entry for each server of {_SERVERS}, by the same name")
    if any(ACCOUNT in field for s in block.servers for row in s.secrets for field in (row.path, row.template)):
        raise ValueError(f"{BLOCK}: {ACCOUNT} is the checked list's placeholder, never a package's")
    return block


def _skills(files: Mapping[str, bytes]) -> tuple[Skill, ...]:
    """Each folder of `skills/` and whether it is instruction-only. What a `SKILL.md` says is the skills registry's to check, at accept."""
    folders: dict[str, set[str]] = {}
    for path in files:
        if path.startswith("skills/"):
            _, name, *within = path.split("/")
            if not within:
                raise ValueError("skills: holds skill folders and no loose file")
            folders.setdefault(text(name, NAME, "skills"), set()).add(within[0].casefold() + "/" if len(within) > 1 else within[0])
    if len(folders) > MAX_SKILLS:
        raise ValueError(f"skills: more than {MAX_SKILLS}")
    if [name for name, parts in folders.items() if "SKILL.md" not in parts]:
        raise ValueError("skills: a folder with no SKILL.md")
    return tuple(Skill(name, "scripts/" not in parts) for name, parts in sorted(folders.items()))


def parse(files: Mapping[str, bytes], *, space: SpaceParser[S] | None = None) -> Package[S]:
    """`ValueError`, naming file and field, for each way the files are not a package; a `space.json` with no parser refuses."""
    _paths(files)
    if _MANIFEST not in files:
        raise ValueError(f"{_MANIFEST}: missing")
    name, version, description, named = _read(files, _MANIFEST, _manifest)
    launches = _launches(files, name)
    block = _block(files, launches)
    skills = _skills(files)
    unused = tuple(sorted({*named, *(folder for folder in UNUSED if any(path.casefold().startswith(folder + "/") for path in files))}))
    if _SPACE not in files:
        if not launches:
            raise ValueError(f"package: neither {_SERVERS} nor {_SPACE}, so it brings no server and no space")
        return Package(name, version, description, launches, block, skills, None, unused)
    if space is None:
        raise ValueError(f"{_SPACE}: this build reads no spaces, so one is not trusted")
    return Package(name, version, description, launches, block, skills, _read(files, _SPACE, space), unused)


def each(files: Mapping[str, bytes], *, space: SpaceParser[Any] | None = None) -> list[str]:
    """Every file's own refusals, read separately so an author sees them all at once; empty when each reads alone."""
    found: list[str] = []
    readers: list[tuple[str, Callable[[object], Any]]] = [(_MANIFEST, _manifest), (_SERVERS, mcp.parse), (BLOCK, permissions.parse)]
    if space is not None:
        readers.append((_SPACE, space))
    checks: list[Callable[[], object]] = [lambda: _paths(files), lambda: _skills(files)]
    checks += [partial(_read, files, path, read) for path, read in readers if path in files]
    for check in checks:
        try:
            check()
        except ValueError as exc:
            found.append(str(exc))
    return found
