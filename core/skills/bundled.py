"""Bundled (system) skills: shipped in the code tree, pinned by hash, able only to tighten a turn.

The one kind trusted without a review: its bytes must equal the policy pin, it is never written at runtime, and
it can only make a turn stricter. A pin is one string, `<name>@sha256:<hex>`, as the gateway's loader takes
`[]string`.

`narrow_tools` intersects a declared `tools:` with a turn's offer, never unions; a chat turn loading one may call
only those tools for the rest of the run here (`skill_ops.py`), while the offered list stays unchanged.
`read(name)` reads every file once, hashes those bytes, checks the pin and parses the same buffer, so the pinned
bytes are the used bytes. A leaf module, so the registry can ask it without a cycle.
"""

from __future__ import annotations

import hashlib
import os
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path, PurePosixPath

from core.security import rails
from core.skills import frontmatter
from core.util.fingerprint import sha256_hex

__all__ = ["bundled_dir", "pins", "reserved_names", "is_reserved", "check", "narrow_tools",
           "PIN_SEPARATOR", "IGNORED", "digest_of", "read", "Bundled", "is_on"]

#: Between a name and its hash in a policy `skills` entry.
PIN_SEPARATOR = "@sha256:"

#: Files outside a bundle's identity: tiny, as anything here can change without moving the hash.
IGNORED = frozenset({".DS_Store"})

#: A prompt section in SKILL.md: marker line, exact text bytes, closing marker line.
_SECTION = re.compile(r"^<!-- prompt:([a-z0-9-]+) -->\n(.*?)^<!-- /prompt:\1 -->\n", re.S | re.M)


def bundled_dir() -> Path:
    """Where bundled skills live in the code tree: `core/skills/bundled/<name>/`."""
    return Path(__file__).resolve().parent / "bundled"


def pins() -> dict[str, str]:
    """Name to pinned sha256, from the policy `skills` entries that carry a pin."""
    out: dict[str, str] = {}
    for entry in rails.granted_skills():
        name, sep, sha = entry.partition(PIN_SEPARATOR)
        if sep and name and sha:
            out[name] = sha
    return out


def reserved_names() -> frozenset[str]:
    """Every name a non-bundled skill may not take: each bundled directory, each policy pin."""
    root = bundled_dir()
    on_disk = {p.name for p in root.iterdir() if p.is_dir()} if root.is_dir() else set()
    return frozenset(on_disk | set(pins()))


def is_reserved(name: str) -> bool:
    return name in reserved_names()


def check(name: str, sha256: str) -> None:
    """Raise `ValueError` unless policy lists `name` pinned to exactly `sha256`."""
    pinned = pins().get(name)
    if pinned is None:
        raise ValueError(
            f"bundled skill {name!r} is not listed in the policy skills list "
            f"as {name}{PIN_SEPARATOR}<hash>; it is refused (computed {sha256})")
    if pinned != sha256:
        raise ValueError(
            f"bundled skill {name!r} does not match its pin: policy lists {pinned}, "
            f"the bytes on disk hash to {sha256}; it is refused")


def narrow_tools(offered: Sequence[str],
                 declared: Iterable[Sequence[str] | None]) -> list[str]:
    """`offered` cut down to what every declaring skill names, never adding one; `None` declares nothing, `()` removes all."""
    kept = list(offered)
    for tools in declared:
        if tools is None:
            continue
        allowed = set(tools)
        kept = [t for t in kept if t in allowed]
    return kept


def digest_of(files: Mapping[str, bytes]) -> str:
    """Identity: sha256 over every file of a bundle, `{posix path: bytes}`; the one definition `registry` and `read` share.

    Path-sensitive and order-independent, over bytes, with length-prefixed entries so `a\nb` cannot collide with
    `a` and `b`.
    """
    digest = hashlib.sha256()
    for rel in sorted((r for r in files if PurePosixPath(r).name not in IGNORED),
                      key=lambda r: PurePosixPath(r).parts):
        digest.update(f"{len(rel)}:{rel}:{sha256_hex(files[rel])};".encode())
    return digest.hexdigest()


@dataclass(frozen=True)
class Bundled:
    """One bundled skill as read: the pinned bytes' text, its prompt sections, its `tools:`."""

    name: str
    sha256: str
    text: str
    sections: Mapping[str, str]
    tools: tuple[str, ...] | None
    #: False when the frontmatter says `default: off`; see `is_on`.
    default_on: bool = True


def is_on(found: Bundled) -> bool:
    """Is this bundled skill in force? Always, unless it says `default: off`; then only when policy names it plainly."""
    return found.default_on or rails.grants_skill(found.name)


def _slurp(directory: Path) -> dict[str, bytes]:
    """Every file of the bundle, read once; a symlink anywhere is refused, as it could change without moving the hash."""
    if directory.is_symlink():
        raise ValueError(f"bundled skill {directory.name!r} is a symlink (the bundle directory "
                         "itself); content behind a link can change without moving the hash, "
                         "so it is refused")
    if not directory.is_dir():
        raise ValueError(f"bundled skill {directory.name!r} is not in the code tree "
                         f"({directory} is not a directory)")
    files: dict[str, bytes] = {}
    for path in sorted(directory.rglob("*")):
        rel = path.relative_to(directory).as_posix()
        if path.is_symlink():
            raise ValueError(
                f"bundled skill {directory.name!r} contains a symlink ({rel}); content behind "
                "a link can change without moving the hash, so it is refused")
        if not path.is_file():
            continue
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as handle:
            files[rel] = handle.read()
    return files


def read(name: str) -> Bundled:
    """The bundled skill `name` from one read of its bytes; `ValueError` naming both hashes unless the pin matches.

    Parsed from the same buffers that were hashed, with no second read.
    """
    directory = bundled_dir() / name
    files = _slurp(directory)
    sha = digest_of(files)
    check(name, sha)
    raw = files.get("SKILL.md")
    if raw is None:
        raise ValueError(f"bundled skill {name!r}: no SKILL.md; it is refused")
    text = raw.decode("utf-8")
    fenced = frontmatter.FENCE.match(text)
    if not fenced:
        raise ValueError(f"bundled skill {name!r}: SKILL.md has no frontmatter fence; it is refused")
    meta = frontmatter.parse(fenced.group(1))
    if str(meta.get("name") or "").strip() != name:
        raise ValueError(f"bundled skill {name!r}: SKILL.md names {meta.get('name')!r}, not its "
                         "directory; it is refused")
    if not str(meta.get("description") or "").strip():
        raise ValueError(f"bundled skill {name!r}: description is required; it is refused")
    tools = frontmatter.declared_tools(text, where=f"bundled skill {name!r} SKILL.md")
    default = str(meta.get("default") or "on").strip().lower()
    if default not in ("on", "off"):
        raise ValueError(f"bundled skill {name!r}: `default:` must be on or off, found "
                         f"{default!r}; it is refused")
    sections: dict[str, str] = {}
    for found in _SECTION.finditer(text[fenced.end():]):
        if found.group(1) in sections:
            raise ValueError(f"bundled skill {name!r}: section {found.group(1)!r} appears "
                             "twice; it is refused")
        sections[found.group(1)] = found.group(2)
    return Bundled(name=name, sha256=sha, text=text, sections=sections, tools=tools,
                   default_on=default == "on")
