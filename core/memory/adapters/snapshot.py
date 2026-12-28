"""Snapshots of the memory folder: a copy taken before curation writes, restorable by id.

Where: `<data>/memory-snapshots/<id>/` (`OPENASSIST_MEMORY_SNAPSHOT_DIR`), never inside the memory folder.
Format: `<id>/memory/…` is a file copy, `<id>/meta.json` says why and when; ids are UTC times, sorting
oldest first, and are built under a hidden name then renamed. In: every regular file, read by handle
without following links (`rootfd.walk`), since the agent writes the folder. Out: symlinks, pipes, hidden
files, `*.lock`, SQLite. Bound: `agent.max_memory_snapshots`, oldest pruned first.

Restore is in place: it snapshots the current folder first (so it can be undone), then writes each
differing note with `safe_write` and removes missing ones with `safe_delete`, compare-and-swapped against
that copy and audited as `owner:restore <id>`. A note changed meanwhile is refused by name. The caller
reindexes.

A snapshot is trusted only if it looks taken by us: a symlinked id, `meta.json` or `memory`, or one dated
in the future, is not listed, pruned or restored.
"""

from __future__ import annotations

import json
import math
import os
import re
import shutil
import stat
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from core import datadir
from core.memory.adapters import folder
from core.memory.adapters import safe_write
from core.types import holds_phrase, new_id
from core.memory.adapters import store
from core.security import rails
from core.util import rootfd
from core.util import shape

__all__ = ["SnapshotError", "Snapshot", "snapshots_dir", "max_snapshots", "take",
           "list_snapshots", "holding", "plan", "restore", "Restored", "RestorePlan", "before_curate",
           "DEFAULT_MAX_SNAPSHOTS"]

#: Used when the policy file carries no `agent.max_memory_snapshots` (an older deployed file).
DEFAULT_MAX_SNAPSHOTS = 14
_ID = re.compile(r"\A\d{8}T\d{6}Z(-\d+)?\Z")
_SKIP_SUFFIXES = (".lock", ".sqlite", ".sqlite3", ".db", ".db-wal", ".db-shm")


class SnapshotError(Exception):
    """A snapshot could not be taken, found, or restored; the folder is as it was."""


@dataclass(frozen=True)
class Snapshot:
    id: str
    reason: str
    files: int


def snapshots_dir() -> Path:
    return datadir.derived("OPENASSIST_MEMORY_SNAPSHOT_DIR", "memory-snapshots")


def max_snapshots() -> int:
    return rails.agent_optional_positive_int("max_memory_snapshots") or DEFAULT_MAX_SNAPSHOTS


def _keep(name: str, folder: bool) -> bool:
    """What a snapshot holds (see IN): not a hidden name, and for a file not a lock or a database."""
    return not name.startswith(".") and (folder or not name.endswith(_SKIP_SUFFIXES))


def _copy(src: Path, top: int) -> int:
    """Copy `src`'s files below `memory/` of `top`, both held by handle, `O_NOFOLLOW` throughout; how many.

    Both folders are the agent's to write, so a path-based copy could follow a planted link or block on a pipe."""
    rootfd.make(top, "memory")
    count = 0
    if not src.is_dir():
        return count
    for rel, handle in rootfd.walk(src, _keep):
        out = rootfd.open_file(top, ["memory", *rel.split("/")], os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o666)
        try:
            with os.fdopen(os.dup(out), "wb") as target:
                shutil.copyfileobj(handle, target)
            seen = os.fstat(handle.fileno())
            os.utime(out, ns=(seen.st_atime_ns, seen.st_mtime_ns))
        finally:
            os.close(out)
        count += 1
    return count


def _build(parent: int, name: str, root: Path, meta: dict[str, object]) -> None:
    """Make and fill snapshot folder `name` under `parent`, by handle, so any planted link refuses (`OSError`)."""
    rootfd.make(parent, name)
    top = rootfd.descend(parent, [name])
    try:
        meta["files"] = _copy(root, top)
        rootfd.write(top, ["meta.json"], json.dumps(meta).encode())
    finally:
        os.close(top)


def _sweep(parent: int) -> None:
    """Remove what a crashed take or prune left in the opened snapshots folder: `.pruning-*`, and `.building-*` over an hour old. By handle: a link is unlinked, never followed."""
    for name in rootfd.children(parent):
        if not name.startswith((".pruning-", ".building-")):
            continue
        try:
            seen = os.stat(name, dir_fd=parent, follow_symlinks=False)         # a dangling link is judged by the link itself
        except OSError:
            continue
        if stat.S_ISLNK(seen.st_mode):
            if name.startswith(".pruning-") or datetime.now().timestamp() - seen.st_mtime > 3600:
                os.unlink(name, dir_fd=parent)
        elif name.startswith(".pruning-") or datetime.now().timestamp() - seen.st_mtime > 3600:
            rootfd.remove(parent, name)


def _new_id(parent: int) -> str:
    """The time, then `-N` past the newest id of the same second — never a name a prune freed."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    taken = [_sort_key(name)[1] for name in rootfd.children(parent) if _ID.match(name) and name.partition("-")[0] == stamp]
    return stamp if not taken else f"{stamp}-{max(taken) + 1}"


def _sort_key(sid: str) -> tuple[str, int]:
    stamp, _, n = sid.partition("-")
    return stamp, int(n or 1)


def _genuine(path: Path) -> bool:
    """An id-shaped directory we could have made: no symlink on the way in, not from the future."""
    if not _ID.match(path.name) or path.is_symlink() or not path.is_dir():
        return False
    meta, tree = path / "meta.json", path / "memory"
    if meta.is_symlink() or tree.is_symlink() or not meta.is_file() or not tree.is_dir():
        return False
    return path.name.partition("-")[0] <= datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _ids() -> list[str]:
    directory = snapshots_dir()
    if directory.is_symlink() or not directory.is_dir():       # a link there is not ours: nothing is listed, so nothing is restored from it
        return []
    return sorted((p.name for p in directory.iterdir() if _genuine(p)), key=_sort_key)


def list_snapshots() -> list[Snapshot]:
    """Oldest first."""
    out = []
    for sid in _ids():
        try:
            meta = json.loads((snapshots_dir() / sid / "meta.json").read_text())
            out.append(Snapshot(sid, str(meta.get("reason", "")), int(meta.get("files", 0))))
        except (OSError, ValueError, TypeError, AttributeError):
            continue
    return out


def holding(phrases: tuple[str, ...], deadline: float = math.inf) -> int:
    """How many snapshots hold one of `phrases` in a note (`holds_phrase`); `TimeoutError` past the `time.monotonic()` `deadline`."""
    found = 0
    for sid in _ids():
        if time.monotonic() > deadline:
            raise TimeoutError("snapshots")
        found += any(holds_phrase(body.decode("utf-8", "replace"), phrases) for body in _read_tree(snapshots_dir() / sid / "memory").values())
    return found


def take(reason: str, *, keep: str | None = None) -> str:
    """Copy the memory folder; return the id. Prunes oldest first, never this id or `keep`.

    The snapshots folder is opened without following links (the agent can write a link there), never
    resolved; the memory root is resolved, as it is a mount or the operator's link."""
    root, directory = store.root().resolve(), snapshots_dir()
    # `samefile` per existing ancestor: APFS is case-insensitive, so a string compare is not enough. Asked of where the folder really is, which is only compared and never opened.
    real = Path(os.path.realpath(directory))
    if root.exists() and any(p.exists() and os.path.samefile(p, root) for p in (real, *real.parents)):
        raise SnapshotError(f"the snapshot directory {directory} is inside the memory folder "
                            f"{root}; the index and the model would see every copy")
    try:
        shape.ensure_folder(directory)
        with rootfd.opened(directory) as parent:
            if parent is None:
                raise OSError(f"{directory} is a link or not a folder, and a name on the volume the agent writes is not followed")
            _sweep(parent)
            sid = _new_id(parent)
            building = f".building-{sid}"
            rootfd.remove(parent, building)
            try:
                _build(parent, building, root, {"id": sid, "reason": reason, "taken": datetime.now(timezone.utc).isoformat()})
                os.rename(building, sid, src_dir_fd=parent, dst_dir_fd=parent)
            except BaseException:
                rootfd.remove(parent, building)
                raise
            ids = _ids()
            # This take's id is never pruned; at the bound with `keep`, the next take prunes.
            prunable = [i for i in ids if i != keep and i != sid]
            for old in prunable[:max(0, len(ids) - max_snapshots())]:
                gone = f".pruning-{old}"
                os.rename(old, gone, src_dir_fd=parent, dst_dir_fd=parent)  # never listed half-deleted
                rootfd.remove(parent, gone)
    except OSError as exc:
        raise SnapshotError(f"could not snapshot {root}: {exc}") from exc
    return sid


@dataclass(frozen=True)
class RestorePlan:
    write: list[str]
    delete: list[str]
    keep: list[str]  # live notes a restore never deletes (`MEMORY.md`)
    refused: dict[str, str] = field(default_factory=dict)  # snapshot notes a differing case variant blocks


@dataclass(frozen=True)
class Restored:
    undo: str
    written: list[str]
    deleted: list[str]
    refused: dict[str, str]
    kept: list[str]


def _require(snapshot_id: str) -> Path:
    have = _ids()
    if snapshot_id not in have:
        raise SnapshotError(f"no snapshot {snapshot_id!r}; "
                            + (f"the ones that exist: {', '.join(have)}" if have
                               else "none exist yet (`openassist memory snapshot` takes one)"))
    return snapshots_dir() / snapshot_id / "memory"


def _read_tree(base: Path) -> dict[str, bytes]:
    """What a snapshot holds of `base`, by its posix path, read through `rootfd.walk` (the live folder and a snapshot directory are both ones the agent can write)."""
    return {rel: handle.read() for rel, handle in rootfd.walk(base, _keep)} if base.is_dir() else {}


def _fold(rel: str) -> str:
    return unicodedata.normalize("NFC", rel).casefold()


def _diff(now: dict[str, bytes], then: dict[str, bytes]) -> RestorePlan:
    """What turning tree `now` into tree `then` writes and deletes. `MEMORY.md` is never deleted.

    A path differing only by case or Unicode form is the same file: left alone if the bytes match,
    else `refused` naming both spellings."""
    live = {_fold(r): r for r in now}
    wanted = {_fold(r) for r in then}
    write: list[str] = []
    refused: dict[str, str] = {}
    for rel in sorted(then):
        if rel in now:
            if now[rel] != then[rel]:
                write.append(rel)
        elif _fold(rel) not in live:
            write.append(rel)
        elif now[live[_fold(rel)]] != then[rel]:
            refused[rel] = f"live note is spelled {live[_fold(rel)]}; its snapshot content was not put back"
    delete, keep = [], []
    for rel in sorted(set(now) - set(then)):
        if rel == folder.MEMORY_FILE:
            keep.append(rel)
        elif _fold(rel) not in wanted:
            delete.append(rel)
    return RestorePlan(write, delete, keep, refused)


def plan(snapshot_id: str) -> RestorePlan:
    """What `restore` would write and delete, by name, against the folder as it is now."""
    return _diff(_read_tree(store.root().resolve()), _read_tree(_require(snapshot_id)))


def restore(snapshot_id: str, *, trace_id: str | None = None) -> Restored:
    """Put the notes back as snapshot `snapshot_id` had them, in place, through the writer."""
    source = _read_tree(_require(snapshot_id))  # read before the undo take can prune anything
    undo = take(f"before restore of {snapshot_id}", keep=snapshot_id)
    trace_id = trace_id or new_id()
    actor = f"owner:restore {snapshot_id}"
    undone = _read_tree(snapshots_dir() / undo / "memory")
    work = _diff(undone, source)
    written: list[str] = []
    deleted: list[str] = []
    refused = dict(work.refused)
    for rel in work.write:
        try:
            expected = (safe_write._store_sha(undone[rel]) if rel in undone
                        else safe_write.NEW_FILE)
            block, body = safe_write.split_frontmatter(source[rel].decode("utf-8"))
            safe_write.safe_write(rel, expected_sha256=expected, body=body, block=block,
                                  trace_id=trace_id, actor=actor)
            written.append(rel)
        except (safe_write.SafeWriteError, store.OutsideFolder, OSError, ValueError) as exc:
            refused[rel] = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    for rel in work.delete:
        try:
            safe_write.safe_delete(rel, expected_sha256=safe_write._store_sha(undone[rel]),
                                   trace_id=trace_id, actor=actor)
            deleted.append(rel)
        except (safe_write.SafeWriteError, store.OutsideFolder, OSError) as exc:
            refused[rel] = str(exc).splitlines()[0] if str(exc) else type(exc).__name__
    return Restored(undo, written, deleted, refused, work.keep)


def before_curate(reason: str = "before curation") -> str | None:
    """Snapshot ahead of a pass that may write: None, or the sentence the pass reports for not writing."""
    root = store.root()
    if os.path.lexists(root) and not root.exists():
        return (f"nothing curated: the memory folder {root} is a dangling link, "
                f"so nothing was written")
    if not root.exists():
        return None  # a fresh install has no folder yet: nothing to protect, nothing to copy
    try:
        take(reason)
    except Exception as exc:  # fail safe: any reason at all means the pass writes nothing
        return f"nothing curated: the memory snapshot failed ({exc}), so nothing was written"
    return None
