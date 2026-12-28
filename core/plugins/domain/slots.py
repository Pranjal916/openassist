"""A folder slot, the plugin's side: a declared file with `many` whose folders the owner adds one at a time.

The slot path is never a mount; folders stand at `<path>/<name>` within the ceiling. One slot per spec, no declared
path at, above or below it. The broker rechecks the rules every start; these only keep the console from writing
what it would refuse.
"""

from __future__ import annotations

import posixpath
import re
import unicodedata
from collections.abc import Collection, Iterable, Sequence
from typing import TYPE_CHECKING

from core.workload.slots import MANY_MAX, NAME_MAX, folder_name

if TYPE_CHECKING:
    from core.plugins.domain.workload_spec import FsEntry

__all__ = ["MANY_MAX", "check", "folder_name", "governing", "misuse", "name_for", "slot"]

_PART = re.compile(r"[^a-z0-9._-]+")


def _overlaps(a: str, b: str) -> bool:
    return a == b or a.startswith(b + "/") or b.startswith(a + "/")


def check(files: Sequence[FsEntry]) -> None:
    """`ValueError` when the files make a slot ambiguous: two slots, a bad slot path, or a declared path at, above or below one."""
    slots = [f for f in files if f.many]
    if len(slots) > 1:
        raise ValueError("fs: at most one path takes many folders")
    for entry in slots:
        if entry.path == "/" or posixpath.normpath(entry.path) != entry.path:
            raise ValueError("fs.path: a path that takes many folders is plain, absolute and not /")
        if any(other is not entry and _overlaps(other.path, entry.path) for other in files):
            raise ValueError("fs.path: no other path is at, above or below the one that takes many folders")


def slot(files: Iterable[FsEntry]) -> FsEntry | None:
    """The spec's one slot, if it declares one."""
    return next((f for f in files if f.many), None)


def governing(files: Iterable[FsEntry], path: str) -> FsEntry | None:
    """The declared entry answering for a row at `path`: the exact path, or the slot it sits directly under; else `None`."""
    return next((f for f in files if (f.path == path and not f.many) or (f.many and folder_name(f.path, path) is not None)), None)


def misuse(files: Sequence[FsEntry], paths: Sequence[str]) -> tuple[str, str] | None:
    """The first slot rule `paths` break as `(code, sentence)`, or `None`: at the slot, not one clean name, or over `MANY_MAX`."""
    entry = slot(files)
    if entry is None:
        return None
    for path in paths:
        if path == entry.path:
            return "slot_itself", f"{path} takes folders under it, each at {path}/<name>, and is not a folder itself."
        if path.startswith(entry.path + "/") and folder_name(entry.path, path) is None:
            return "slot_name", (f"{path} is not one folder directly under {entry.path}, named with lower-case letters, digits, . _ and -, "
                                 "1 to 64 characters.")
    if sum(folder_name(entry.path, path) is not None for path in paths) > MANY_MAX:
        return "slot_full", f"{entry.path} takes at most {MANY_MAX} folders."
    return None


def name_for(host_dir: str, taken: Collection[str]) -> str:
    """A folder's slot name from its host path's last component: lower ASCII, dashes, 64 characters, numbered when taken."""
    last = host_dir.rstrip("/").rpartition("/")[2]
    ascii_ = unicodedata.normalize("NFKD", last).encode("ascii", "ignore").decode()
    base = _PART.sub("-", ascii_.lower()).strip("-.")[:NAME_MAX].strip("-.") or "folder"
    name, n = base, 1
    while name in taken:
        n += 1
        suffix = f"-{n}"
        name = base[:NAME_MAX - len(suffix)] + suffix
    return name

