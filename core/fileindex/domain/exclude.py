"""What is never indexed. A pattern with no `/` names any file or folder at any depth (`node_modules`, `*.key`); one with a `/` is a path from the folder's top
(`Documents/Private`, `taxes/*.pdf`). Matching is by name, case-insensitive, with `*` and `?` and no other mark; a folder that matches is not entered, so nothing under it is
listed or read. The shipped patterns can be added to and never taken away: they are the ones that keep keys, secrets and other programs' state out of an index.
"""

from __future__ import annotations

import fnmatch
from collections.abc import Iterable, Sequence

__all__ = ["DEFAULTS", "MAX_OWN", "MAX_PATTERN", "excluded", "refusal"]

#: Never indexed, whoever asks. `Private` is the folder a person names for what they do not want read.
DEFAULTS: tuple[str, ...] = (".git", "node_modules", ".ssh", ".env", ".env.*", "*.key", "*.pem", "*.p12", "id_rsa*", "service-account*.json", "credentials*", "*.secret", "Private")
MAX_OWN = 40
MAX_PATTERN = 120


def refusal(pattern: str) -> str:
    """Why `pattern` cannot be one, or "" when it can: one printable line of a few words with no `..`, no leading `/`, and no mark but `*` and `?`."""
    if not pattern or pattern != pattern.strip() or len(pattern) > MAX_PATTERN or not pattern.isprintable():
        return f"a pattern is one printable line of 1 to {MAX_PATTERN} characters with no space at either end"
    if pattern.startswith("/") or ".." in pattern.split("/") or "[" in pattern or "]" in pattern or "\\" in pattern:
        return "a pattern is a name or a path from the folder's top, with * and ? and no .. or [ ]"
    if pattern.strip("*?/") == "":
        return "a pattern that matches everything would index nothing"
    return ""


def _hit(pattern: str, parts: Sequence[str]) -> bool:
    want = pattern.lower().strip("/")
    if "/" not in want:
        return any(fnmatch.fnmatchcase(part.lower(), want) for part in parts)
    pieces = want.split("/")
    return len(parts) >= len(pieces) and all(fnmatch.fnmatchcase(part.lower(), piece) for part, piece in zip(parts, pieces, strict=False))


def excluded(rel: str, patterns: Iterable[str]) -> bool:
    """Whether the file or folder at `rel` (from the folder's top, `/`-separated) matches a pattern at it or above it."""
    parts = [part for part in rel.split("/") if part]
    return any(_hit(pattern, parts) for pattern in patterns)
