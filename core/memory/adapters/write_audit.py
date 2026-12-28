"""The write-audit trail: durable JSONL (`memwrite-YYYY-MM-DD.jsonl`) and whole-file diffs for every write.

It proves a write happened and never decides one may; `revert` reads it back. The agent can write this
folder, so it is opened without following links and everything goes through that handle with `O_NOFOLLOW`;
a write whose trail cannot be kept raises before the note changes. `prune` keeps `RETENTION_DAYS` (what
an undo can reach), skipping planted links.
"""

from __future__ import annotations

import dataclasses
import difflib
import fcntl
import json
import logging
import math
import os
import re
import stat
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from time import monotonic

from core.memory.adapters import store as store_mod
from core.security.audit import memwrite_dir
from core.util import rootfd
from core.types import holds_phrase
from core.util import shape

__all__ = ["audit_records", "holding", "RETENTION_DAYS", "Pruned", "prune"]

_log = logging.getLogger(__name__)

# One notion of "line" for the write path (`store._lines`); `revert` reads diffs the same way.
_lines = store_mod._lines

# Appends are atomic only while small; a half-diff last line would lose the record most needed.
MAX_INLINE_DIFF = 8192


def _fsync(fd: int) -> None:
    """fsync that reaches the disk: on Darwin that is `F_FULLFSYNC`."""
    full = getattr(fcntl, "F_FULLFSYNC", None)
    if full is not None:
        try:
            fcntl.fcntl(fd, full)
            return
        except OSError:
            pass  # not supported on this filesystem (a network mount, a tmpfs)
    os.fsync(fd)


def _fsync_dir(directory: Path) -> None:
    """A rename is not durable until the directory entry that names it is."""
    fd = os.open(str(directory), os.O_RDONLY)
    try:
        _fsync(fd)
    finally:
        os.close(fd)


def _audit_file() -> Path:
    """`memwrite-YYYY-MM-DD.jsonl` (UTC), named apart from `gateway-*.jsonl`, which `audit.ingest` globs."""
    directory = memwrite_dir()
    shape.ensure_folder(directory)
    day = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    return directory / f"memwrite-{day}.jsonl"       # nothing resolved: a link at the folder or at the file is `_append_record`'s to refuse


def _append_record(path: Path, record: dict) -> None:
    """One line, one `write()`, then fsync; `ensure_ascii=True` keeps it a short atomic append and the diff exact."""
    line = json.dumps(record, ensure_ascii=True, separators=(",", ":")) + "\n"
    out = _open_in(path.parent, [path.name], os.O_WRONLY | os.O_APPEND | os.O_CREAT)
    with os.fdopen(out, "a", encoding="utf-8", newline="\n") as handle:
        handle.write(line)
        handle.flush()
        _fsync(handle.fileno())


def _open_in(directory: Path, parts: list[str], flags: int) -> int:
    """A descriptor for the file at `parts` under `directory`, refusing links on the way (`OSError`).

    Folders above it are made; a new file takes its folder's shape (0600 on the console's volume)."""
    shape.ensure_folder(directory)       # the folder and what is above it are the console's to make; a link at the folder itself passes this and is `opened`'s to refuse
    with rootfd.opened(directory) as fd:
        if fd is None:
            raise OSError(f"{directory} is not a plain folder")
        return rootfd.open_file(fd, parts, flags)


def _open_lock(name: str) -> int:
    """The lock file `name` in `locks/` of the write trail's folder, made if missing."""
    return _open_in(memwrite_dir(), ["locks", name], os.O_CREAT | os.O_RDWR)


def _diff_text(before: str, after: str, label: str) -> str:
    """Full unified diff of the whole file, never truncated: with the current file it recovers the old one."""
    out: list[str] = []
    for line in difflib.unified_diff(
        _lines(before), _lines(after), fromfile=f"a/{label}", tofile=f"b/{label}", lineterm="\n",
    ):
        out.append(line if line.endswith("\n") else line + "\n\\ No newline at end of file\n")
    return "".join(out)


def _retain_diff(audit_id: str, diff: str) -> Path:
    """The sidecar, fsynced before the intent naming it; `newline=""` keeps CRLF bytes, `diff_sha256` catches lossy reads."""
    diff_path = memwrite_dir() / "memwrite" / f"{audit_id}.diff"
    out = _open_in(memwrite_dir(), ["memwrite", diff_path.name], os.O_WRONLY | os.O_CREAT | os.O_EXCL)
    with os.fdopen(out, "w", encoding="utf-8", newline="") as handle:
        handle.write(diff)
        handle.flush()
        _fsync(handle.fileno())
    _fsync_dir(diff_path.parent)
    return diff_path


def _with_inline_diff(record: dict, diff: str) -> dict:
    """The record with the diff inlined if the serialised line fits `MAX_INLINE_DIFF`."""
    candidate = dict(record, diff=diff)
    return candidate if len(json.dumps(candidate)) <= MAX_INLINE_DIFF else record


def audit_records(audit_id: str) -> list[dict]:
    """Every record for one write in order (`intent`, then `commit`), scanning every day file."""
    directory = memwrite_dir()
    if not directory.is_dir():
        return []
    found: list[dict] = []
    for path in sorted(directory.glob("memwrite-*.jsonl")):
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line in lines:
            if not line.strip():
                continue
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue  # a torn last line after a crash is not a reason to stop reading
            if record.get("audit_id") == audit_id:
                found.append(record)
    return found


def holding(phrases: tuple[str, ...], deadline: float = math.inf) -> int:
    """How many writes the trail keeps a diff of (inline or beside it) hold one of `phrases` (`holds_phrase`); `TimeoutError` past the
    `time.monotonic()` `deadline`."""
    directory, found = memwrite_dir(), set()
    for path in sorted(directory.glob("memwrite-*.jsonl")):
        if monotonic() > deadline:
            raise TimeoutError("undo log")
        for line in ("" if path.is_symlink() else path.read_text(encoding="utf-8", errors="replace")).splitlines():
            try:
                record = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(record, dict) and holds_phrase(str(record.get("diff") or ""), phrases):
                found.add(record.get("audit_id"))
    for path in (directory / "memwrite").glob("*.diff"):
        if monotonic() > deadline:
            raise TimeoutError("undo log")
        if not path.is_symlink() and holds_phrase(path.read_text(encoding="utf-8", errors="replace"), phrases):
            found.add(path.stem)
    return len(found)


#: How many days back an undo can reach.
RETENTION_DAYS = 90
_DAY_FILE = re.compile(r"memwrite-(\d{4}-\d{2}-\d{2})\.jsonl")


@dataclasses.dataclass(frozen=True)
class Pruned:
    """What one prune removed: the day files, oldest first, and how many diffs."""

    days: tuple[str, ...] = ()
    diffs: int = 0


def _day_of(name: str) -> date | None:
    found = _DAY_FILE.fullmatch(name)
    if found is None:
        return None
    try:
        return datetime.strptime(found.group(1), "%Y-%m-%d").date()
    except ValueError:
        return None


def _regular(fd: int, name: str) -> os.stat_result | None:
    """The `stat` of `name` when it is a plain file directly in the opened folder; a link, a folder or a name that is gone answers None."""
    try:
        info = os.stat(name, dir_fd=fd, follow_symlinks=False)
    except OSError:
        return None
    return info if stat.S_ISREG(info.st_mode) else None


def _remove(fd: int, name: str) -> bool:
    try:
        os.unlink(name, dir_fd=fd)
    except OSError as exc:
        _log.error("memory write trail: %s could not be removed: %s", name, exc)
        return False
    return True


def prune(*, now: datetime | None = None) -> Pruned:
    """Delete the day files and diffs past the window, oldest first, log what went and return it. Missing, linked or unreadable folders prune nothing."""
    today = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).date()
    first_kept = today - timedelta(days=RETENTION_DAYS)
    began = datetime.combine(first_kept, time.min, tzinfo=timezone.utc).timestamp()
    gone_days: list[str] = []
    gone_diffs = 0
    with rootfd.opened(memwrite_dir()) as fd:
        if fd is None:
            return Pruned()
        try:
            below = rootfd.descend(fd, ["memwrite"])
        except OSError:
            below = None
        try:
            if below is not None:
                for name in sorted(rootfd.children(below)):
                    info = _regular(below, name)
                    if name.endswith(".diff") and info is not None and info.st_mtime < began and _remove(below, name):
                        gone_diffs += 1
        finally:
            if below is not None:
                os.close(below)
        for name in sorted(rootfd.children(fd)):
            day = _day_of(name)
            if day is not None and day < first_kept and _regular(fd, name) is not None and _remove(fd, name):
                gone_days.append(name)
    if gone_days or gone_diffs:
        _log.info("memory write trail: removed %d day file(s) (%s to %s) and %d diff(s) older than %d days",
                  len(gone_days), gone_days[0] if gone_days else "-", gone_days[-1] if gone_days else "-", gone_diffs, RETENTION_DAYS)
    return Pruned(tuple(gone_days), gone_diffs)
