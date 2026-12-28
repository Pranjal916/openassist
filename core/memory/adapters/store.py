"""Markdown is the source of truth: the memory folder's files, and where a caller's path becomes real.

The index is rebuilt from these files, so a hand edit is an edit. Every path resolves here and is refused,
never clamped, outside the folder: the model has a shell, so `../` is real.
"""

from __future__ import annotations

import os
import re
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from core import datadir
from core.util.fingerprint import sha256_hex
from datetime import datetime, timezone

__all__ = ["Note", "root", "resolve", "read", "walk", "render_block", "OutsideFolder"]

_FRONTMATTER = re.compile(r"\A---\r?\n(.*?)\r?\n---\r?\n?", re.DOTALL)


class OutsideFolder(ValueError):
    """A path resolving outside the memory folder. Raised, not clamped, so a write never lands elsewhere reporting success."""


@dataclass(frozen=True)
class Note:
    path: str  # relative to the folder, always posix-style
    title: str
    body: str
    sha256: str
    bytes: int
    created_ts: int | None = None
    tags: tuple[str, ...] = ()
    #: The frontmatter an area note carries: `question`, `aliases`, `as_of`, `volatility`, `review`.
    question: str = ""
    aliases: tuple[str, ...] = ()
    as_of: str = ""
    volatility: str = ""
    review: str = ""
    #: A synced mail note's Gmail labels (`INBOX, CATEGORY_PROMOTIONS`), which tell bulk mail from a person's.
    labels: tuple[str, ...] = ()

    @property
    def excerpt(self) -> str:
        text = " ".join(self.body.split())
        return text[:280] + ("…" if len(text) > 280 else "")


def root() -> Path:
    """The memory folder: `OPENASSIST_MEMORY_DIR`, else `<data>/memory`."""

    return datadir.derived("OPENASSIST_MEMORY_DIR", "memory")


def resolve(relative: str) -> Path:
    """Resolve a caller's path and check containment: `..`, absolute paths and symlinks out all fail."""
    base = root().resolve()
    candidate = (base / (relative or "")).resolve()
    if candidate != base and not candidate.is_relative_to(base):
        raise OutsideFolder(f"{relative!r} resolves outside the memory folder ({candidate}).")
    return candidate


#: A YAML block-sequence item: optional indent, a dash, whitespace (the fences are consumed first).
_SEQ_ITEM = re.compile(r"^[ \t]*-[ \t]+(.*)$")


def _parse_frontmatter(text: str) -> tuple[dict[str, str], str]:
    """Frontmatter as a flat `key -> value` map, block sequences folded to a comma list.

    Obsidian writes tags as a block sequence; reading only `key: value` lines would lose them. Joined
    with ", " so `_tags_of` reads all three shapes alike (`tests/memory/test_frontmatter_tags.py`).
    """
    match = _FRONTMATTER.match(text)
    if not match:
        return {}, text
    meta: dict[str, str] = {}
    #: The key a following block sequence belongs to: set only by a key with an empty value, so an
    #: indented line never folds into a scalar like the title.
    seq_key: str | None = None
    for line in match.group(1).splitlines():
        item = _SEQ_ITEM.match(line)
        if item is not None and seq_key is not None:
            value = item.group(1).strip().strip('"').strip("'")
            if value:
                meta[seq_key] = (f"{meta[seq_key]}, {value}"
                                 if meta.get(seq_key) else value)
            continue
        if ":" in line:
            name, _, value = line.partition(":")
            key = name.strip().lower()
            meta[key] = value.strip().strip('"').strip("'")
            seq_key = key if not meta[key] else None
        elif line.strip():
            seq_key = None            # any other content ends the block
    return meta, text[match.end():]


def _title_of(meta: dict[str, str], body: str, path: Path) -> str:
    if meta.get("title"):
        return meta["title"]
    for line in body.splitlines():
        if line.startswith("# "):
            return line[2:].strip()
    return path.stem.replace("-", " ").replace("_", " ")


def _created_of(meta: dict[str, str]) -> int | None:
    raw = meta.get("created") or meta.get("date")
    if not raw:
        return None

    # An ISO timestamp with an offset is honoured; a naive one is UTC.
    try:
        parsed = datetime.fromisoformat(raw.strip())
    except ValueError:
        parsed = None
    if parsed is not None:
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return int(parsed.timestamp() * 1000)

    for fmt in ("%Y-%m-%d", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d %H:%M:%S"):
        try:
            return int(datetime.strptime(raw[:19], fmt).replace(tzinfo=timezone.utc).timestamp() * 1000)
        except ValueError:
            continue
    return None


def _tags_of(meta: dict[str, str]) -> tuple[str, ...]:
    """`tags: [a, b]` or `tags: a, b`: both shapes appear in real vaults."""
    raw = (meta.get("tags") or "").strip().strip("[]")
    return tuple(t for t in (part.strip().strip("\"'") for part in raw.split(",")) if t)


# ------------------------------------------------------------------ rendering a block

#: A top-level key as written: unquoted, column zero, then a colon (a quoted key is left alone).
_KEY_LINE = re.compile(r"\A([A-Za-z0-9_][^:\r\n]*?)[ \t]*:")
#: A block-sequence item at column zero (`- a`), which YAML allows under its key.
_LIST_ITEM = re.compile(r"\A-(?:\s|\Z)")


def _lines(text: str) -> list[str]:
    """Split on `\\n` only, terminators kept: `"".join(_lines(t)) == t`.

    Not `str.splitlines`, which also breaks on `\\v`, U+2028 and others: one notion of line for the write path.
    """
    parts = text.split("\n")
    tail = parts.pop()
    lines = [part + "\n" for part in parts]
    if tail:
        lines.append(tail)
    return lines


def _key_regions(inner: list[str]) -> list[tuple[str, int, int]]:
    """(key, start, end-exclusive) for each top-level key: its line plus continuations and interior blanks."""
    regions: list[tuple[str, int, int]] = []
    index = 0
    while index < len(inner):
        content = inner[index].rstrip("\r\n")
        match = _KEY_LINE.match(content) if content else None
        if not match:
            index += 1
            continue
        last, probe = index, index + 1
        while probe < len(inner):
            following = inner[probe].rstrip("\r\n")
            if not following.strip():
                probe += 1  # provisional: kept only if a continuation follows
                continue
            if following[0] in " \t" or _LIST_ITEM.match(following):
                last = probe
                probe += 1
                continue
            break
        regions.append((match.group(1), index, last + 1))
        index = last + 1
    return regions


def _one_line(key: str, value: str) -> None:
    """Refuse a value that is not one line to every reader: it could open a frontmatter line like `created`."""
    if len(("x" + value).splitlines()) > 1:
        raise ValueError(
            f"frontmatter value for {key!r} contains a line break; a value is one line")


def _render_line(key: str, value: object, newline: str, indent: str) -> str:
    """One key's lines, terminator included — the only place a frontmatter line is made."""
    if not isinstance(key, str) or not key or key.strip() != key:
        raise ValueError(
            f"frontmatter key {key!r} is not a usable key: readers strip whitespace, so "
            f"it would set a different key than the one named")
    probe = _KEY_LINE.match(f"{key}:")
    if not probe or probe.group(1) != key:
        raise ValueError(f"frontmatter key {key!r} would not round-trip as a top-level key")
    if isinstance(value, str):
        _one_line(key, value)
        return (f"{key}:" if value == "" else f"{key}: {value}") + newline
    if isinstance(value, (list, tuple)):
        for item in value:
            if not isinstance(item, str):
                raise ValueError(f"frontmatter item {item!r} under {key!r} is not a string")
            _one_line(key, item)
        return f"{key}:{newline}" + "".join(f"{indent}- {item}{newline}" for item in value)
    raise ValueError(
        f"frontmatter value for {key!r} must be a string or a list of strings; got "
        f"{type(value).__name__}")


def render_block(meta: Mapping[str, object], existing_block: str = "") -> str:
    """The frontmatter block for a note this product manages.

    `meta`'s keys are rendered here; every other key passes through as its raw lines. No YAML library,
    which would reformat what we did not touch. Existing keys keep their place, new ones go before the
    closing fence, and this writes every newline so no caller byte opens a line. A key the file carries
    twice is refused (`ValueError`).
    """
    newline = "\r\n" if "\r\n" in existing_block else "\n"
    lines = _lines(existing_block) if existing_block else [f"---{newline}", f"---{newline}"]
    inner = lines[1:-1]
    indent = "  "
    for line in inner:
        stripped = line.lstrip(" \t")
        if stripped.startswith("- "):
            indent = line[:len(line) - len(stripped)]
            break
    for key, value in meta.items():
        matches = [r for r in _key_regions(inner) if r[0].casefold() == str(key).casefold()]
        if len(matches) > 1:
            raise ValueError(
                f"frontmatter key {key!r} appears {len(matches)} times at top level; "
                f"whichever one was edited, a reader could still see the other")
        if matches:
            written, start, end = matches[0]
            inner[start:end] = [_render_line(written, value, newline, indent)]
        else:
            inner.append(_render_line(key, value, newline, indent))
    if not existing_block and not meta:
        return ""
    return lines[0] + "".join(inner) + lines[-1]


def read(relative: str) -> Note:
    path = resolve(relative)
    raw = path.read_text(encoding="utf-8", errors="replace")
    meta, body = _parse_frontmatter(raw)
    return Note(
        path=str(path.relative_to(root().resolve())).replace(os.sep, "/"),
        title=_title_of(meta, body, path),
        body=body.strip(),
        sha256=sha256_hex(raw, "replace"),
        bytes=len(raw.encode("utf-8", "replace")),
        created_ts=_created_of(meta),
        tags=_tags_of(meta),
        question=meta.get("question", ""),
        aliases=_tags_of({"tags": meta.get("aliases", "")}),
        as_of=meta.get("as_of", ""), volatility=meta.get("volatility", "").lower(),
        review=meta.get("review", ""), labels=_tags_of({"tags": meta.get("labels", "")}),
    )


def walk() -> list[Note]:
    """Every note in the folder; `_`- and `.`-prefixed files are temporaries and skipped."""
    # Resolve before globbing, so paths compare against a resolved root.
    base = root().resolve()
    if not base.is_dir():
        return []
    notes: list[Note] = []
    for path in sorted(base.rglob("*.md")):
        if path.name.startswith(("_", ".")):
            continue
        try:
            notes.append(read(str(path.relative_to(base))))
        except (OSError, OutsideFolder):
            continue  # an unreadable note is skipped, never fatal to a reindex
    return notes
