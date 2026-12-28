"""Unpack a `fetch_source` repo tarball in `sources/` on the runner's disk, so the model never runs `tar`.

The gateway holds `tar x... && cd x` (the archive could make `x` a link out; `movesAfterLink`). Link-safe by
construction, into a fresh `mkdtemp` folder renamed into place at the end: (1) only members under the one top
folder, stripped; (2) directories, files and hard links to files first, through `tarfile.data_filter` (no
absolute path, `..`, device, setuid/setgid/sticky, group/other write or archive owner); (3) symlinks last,
then every link resolved on disk and removed when it lands outside (chains included).
No `.git` at any depth, nor a bare repository's `config`, `config.worktree` or `commondir`: they name
programs a no-card `git status` runs (`protocol.GIT_FORCED` is the second wall). An npm `package/` unpacks
the same way under `<pkg>-<ver>`, its `.tgz` kept. Bounded by `UNPACK_FILES_MAX`, `UNPACK_BYTES_MAX` (read
from headers first) and free disk; a failure removes the folder, a success the archive unless kept.
"""

from __future__ import annotations

import os
import posixpath
import re
import shutil
import tarfile
import tempfile
from dataclasses import dataclass
from pathlib import Path

__all__ = ["Unpacked", "UNPACK_BYTES_MAX", "UNPACK_FILES_MAX", "unpack"]

#: The most an archive may unpack to: `/workspace` is a 1 GiB tmpfs (`docker-compose.yml`), and the tarball sits beside it until the end.
UNPACK_BYTES_MAX = 768 << 20

#: The most members an archive may hold.
UNPACK_FILES_MAX = 100_000

#: How many tries a free name gets (`<top>`, `<top>-2`, …) when the folder is already in the workspace.
_NAME_TRIES = 50

#: How many names of left-out members the answer carries.
_DROPPED_SHOWN = 5

#: A git directory's name, and what a folder holding a `HEAD` (a bare repository) loses: the files git reads its settings from.
_GIT_DIR = ".git"
_BARE_SETTINGS = frozenset({"config", "config.worktree", "commondir"})

_FOLDER = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,200}")


@dataclass(frozen=True)
class Unpacked:
    #: The folder made, absolute, on the runner's disk; "" on a failure.
    folder: str = ""
    #: How many files (links included) it holds.
    files: int = 0
    #: How many members were left out, and the first few of their names as the archive spelled them.
    dropped: int = 0
    dropped_names: tuple[str, ...] = ()
    #: Why nothing was unpacked; "" on a success.
    error: str = ""


def _below(name: str, top: str) -> str | None:
    """`name` relative to the top folder ("" for the folder itself), or None when it is not under it."""
    name = name.rstrip("/")
    if name == top:
        return ""
    return name[len(top) + 1:] if name.startswith(top + "/") else None


def _inside(path: str, root: str) -> bool:
    return path == root or path.startswith(root + os.sep)


def unpack(archive: Path, root: Path, *, name: str = "", keep: bool = False) -> Unpacked:
    """Unpack `archive`, a `.tar.gz` or `.tgz` in a `sources/` folder under `root`, into a new folder beside that `sources/`, named `name` or,
    when none is given, for the archive's top folder; `keep` leaves the archive in `sources/`. It never raises; a refusal says why in `error`."""
    if name and (not _FOLDER.fullmatch(name) or ".." in name):
        return Unpacked(error=f"{name!r} is not a folder name this machine unpacks into")
    try:
        real_root = os.path.realpath(root)
        real = os.path.realpath(archive)
        if not _inside(real, real_root) or Path(real).parent.name != "sources" or os.path.islink(archive) or not os.path.isfile(real):
            return Unpacked(error=f"{archive} is not a file in a sources/ folder of the workspace")
        into = str(Path(real).parent.parent)
        with tarfile.open(real, mode="r:gz") as tar:
            return _unpack(tar, real, into, name, keep)
    except (tarfile.TarError, EOFError, OSError, ValueError, KeyError) as exc:  # KeyError: a hard link listed before its target
        return Unpacked(error=f"it could not be unpacked ({type(exc).__name__}: {exc})")


def _unpack(tar: tarfile.TarFile, archive: str, into: str, wanted: str, keep: bool) -> Unpacked:
    members, total = [], 0
    for member in tar:
        members.append(member)
        total += max(member.size, 0) if member.isreg() else 0
        if len(members) > UNPACK_FILES_MAX:
            return Unpacked(error=f"it holds more than {UNPACK_FILES_MAX:,} entries, more than this machine unpacks")
        if total > UNPACK_BYTES_MAX:
            return Unpacked(error=f"it unpacks to more than {UNPACK_BYTES_MAX:,} bytes, more than this machine unpacks")
    top = members[0].name.split("/", 1)[0] if members else ""
    if not _FOLDER.fullmatch(top) or ".." in top:
        return Unpacked(error="it does not unpack into one folder")
    if total > shutil.disk_usage(into).free:
        return Unpacked(error=f"it unpacks to {total:,} bytes, more than the workspace has free")

    dropped: list[str] = []
    regular = {m.name.rstrip("/") for m in members if m.isreg()}
    bare = {posixpath.dirname(rel) for rel in (_tidy(_below(m.name, top)) for m in members) if posixpath.basename(rel) == "HEAD"}
    first, links = [], []
    for member in members:
        rel = _below(member.name, top)
        if rel == "":
            continue
        if rel is None or _git_settings(_tidy(rel), bare) or not (member.isdir() or member.isreg() or member.islnk() or member.issym()):
            dropped.append(member.name)
            continue
        changes: dict = {"name": rel}
        if member.islnk():
            target = _below(member.linkname, top)
            if not target or member.linkname.rstrip("/") not in regular:
                dropped.append(member.name)
                continue
            changes["linkname"] = target
        (links if member.issym() else first).append(member.replace(**changes, deep=False))

    staging = tempfile.mkdtemp(prefix=".unpack-", dir=into)
    kept = False
    try:
        def checked(member: tarfile.TarInfo, dest: str) -> tarfile.TarInfo | None:
            try:
                return tarfile.data_filter(member, dest)
            except tarfile.FilterError:
                dropped.append(f"{top}/{member.name}")
                return None

        tar.extractall(staging, members=first, filter=checked)
        # A link whose own place is already a folder or a file the archive gave is left out, never put over it.
        tar.extractall(staging, members=[m for m in links if not _lexists_or_drop(staging, m, top, dropped)], filter=checked)
        _drop_links_out(staging, top, dropped)
        files = sum(len(names) + sum(os.path.islink(os.path.join(at, d)) for d in dirs) for at, dirs, names in os.walk(staging))
        os.chmod(staging, 0o755)
        name = _free_name(into, wanted or top)
        if not name:
            return Unpacked(error=f"{wanted or top} and {_NAME_TRIES} other names for it are already in the workspace")
        os.rename(staging, os.path.join(into, name))
        kept = True
    finally:
        if not kept:
            shutil.rmtree(staging, ignore_errors=True)
    if not keep:
        os.unlink(archive)
    return Unpacked(folder=os.path.join(into, name), files=files, dropped=len(dropped), dropped_names=tuple(dropped[:_DROPPED_SHOWN]))


def _tidy(rel: str | None) -> str:
    """A member's name below the top folder as git would walk it (`a/./b//c` is `a/b/c`); "" for one outside it."""
    return posixpath.normpath(rel) if rel else ""


def _git_settings(rel: str, bare: set[str]) -> bool:
    """Whether `rel` is, or is under, a `.git`, or a bare repository's settings file (or under one): what a fetched tree never brings."""
    parts = rel.split("/")
    return _GIT_DIR in parts or any(part in _BARE_SETTINGS and "/".join(parts[:i]) in bare for i, part in enumerate(parts))


def _lexists_or_drop(staging: str, member: tarfile.TarInfo, top: str, dropped: list[str]) -> bool:
    if os.path.lexists(os.path.join(staging, member.name)):
        dropped.append(f"{top}/{member.name}")
        return True
    return False


def _drop_links_out(staging: str, top: str, dropped: list[str]) -> None:
    """Remove every link in the tree that resolves outside it, until none does: removing one can change where another resolves."""
    root = os.path.realpath(staging)
    while True:
        out = [os.path.join(at, n) for at, dirs, names in os.walk(staging) for n in (*dirs, *names)
               if os.path.islink(os.path.join(at, n)) and not _inside(os.path.realpath(os.path.join(at, n)), root)]
        if not out:
            return
        for path in out:
            os.unlink(path)
            dropped.append(f"{top}/{os.path.relpath(path, staging)}")


def _free_name(into: str, top: str) -> str:
    for n in range(1, _NAME_TRIES + 1):
        name = top if n == 1 else f"{top}-{n}"
        if not os.path.lexists(os.path.join(into, name)):
            return name
    return ""
