"""`./install.sh update`'s three database steps, run in a one-shot console container: is anything running, copy the state database
before the new version starts, and put the copy back on a rollback.

THE COPY IS SQLITE'S BACKUP CALL, taken with nothing writing (the update has stopped the stack), into the state volume at 0600 in a
0700 directory of the console's uid: never the repository folder, and not readable by the agent, which shares the volume. Its sha256 is
printed for `install.sh` to hold, and a restore refuses a copy that does not match it: the new version's agent runs between the copy
and a failed health check, and could otherwise swap in a database of its own making.

A RESTORE CARRIES EVERY SPENT APPROVAL FORWARD. A spend is one-way (`approvals.spent_at`, migration 103: a spent card approves nothing
again), as the backup's never-restore list is (`core.db.backup.archive.NEVER`), so a card spent by the version that failed stays spent in the copy put
back. Only cards the copy holds can be carried; one made after the copy is not in it, so nothing can approve with it.
"""

from __future__ import annotations

import contextlib
import hashlib
import os
import sqlite3
import stat
from pathlib import Path

from core.util import shape

__all__ = ["COPY_NAME", "busy", "copy", "restore", "UpdateRefused"]

#: The copy's name inside its directory (`<state>/update/`).
COPY_NAME = "before-update.db"

#: The statuses a run is still going in (`core.runs.cancel.UNSETTLED`, which this layer cannot import).
_GOING = ("queued", "running")


class UpdateRefused(RuntimeError):
    """A copy or restore that would not be safe; the message says why, for the update to print."""


def busy(conn: sqlite3.Connection) -> int:
    """How many turns and tasks are going. The rows are ones the agent writes, so the update waits on this only up to its cap."""
    return int(conn.execute(f"SELECT COUNT(*) FROM runs WHERE status IN ({','.join('?' * len(_GOING))})", _GOING).fetchone()[0])


def _own_directory(directory: Path) -> None:
    """`directory` exists, is a real directory of this uid, and is closed to everyone else (0700)."""
    if not os.path.lexists(directory):
        shape.ensure_folder(directory)
    st = os.lstat(directory)
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        raise UpdateRefused(f"{directory} is not a directory this user owns, so a copy there could be read or replaced by another")
    os.chmod(directory, 0o700)


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    with os.fdopen(fd, "rb") as handle:
        for block in iter(lambda: handle.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _fresh_file(path: Path) -> None:
    """`path` empty at 0600, refusing a link planted in its place; the stack is stopped, so nothing else writes here meanwhile."""
    os.close(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600))
    os.chmod(path, 0o600)


def copy(db: Path, directory: Path) -> tuple[Path, str]:
    """Copy the database at `db` into `directory/COPY_NAME` at 0600 with SQLite's backup call; returns the copy and its sha256."""
    if not db.is_file():
        raise UpdateRefused(f"there is no database at {db} to copy")
    _own_directory(directory)
    target, partial = directory / COPY_NAME, directory / f"{COPY_NAME}.partial"
    _fresh_file(partial)
    with contextlib.closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as source, \
            contextlib.closing(sqlite3.connect(partial)) as into:
        source.backup(into)
        # ONE FILE: the digest covers every byte the restore will read, so no write-ahead log can sit beside it.
        into.execute("PRAGMA journal_mode=DELETE")
    os.chmod(partial, 0o600)
    os.replace(partial, target)
    return target, _sha256(target)


def _spent(conn: sqlite3.Connection) -> list[sqlite3.Row]:
    """The spent cards of a database, or none where its schema has no spend stamp yet."""
    columns = {row[1] for row in conn.execute("PRAGMA table_info(approvals)")}
    if "spent_at" not in columns:
        return []
    return conn.execute("SELECT id, trace_id, spent_at, spent_by FROM approvals WHERE spent_at IS NOT NULL").fetchall()


def restore(db: Path, directory: Path, sha256: str) -> int:
    """Put the copy back over `db`, after carrying into it every approval the database at `db` has spent since. Returns how many were
    carried. Refuses a copy whose sha256 is not `sha256`."""
    held = directory / COPY_NAME
    _own_directory(directory)
    beside = [name for name in (f"{COPY_NAME}-wal", f"{COPY_NAME}-journal") if os.path.lexists(directory / name)]
    if beside:
        raise UpdateRefused(f"{', '.join(beside)} sits beside the copy, and SQLite would read it into what is put back")
    try:
        st = os.lstat(held)
    except FileNotFoundError:
        raise UpdateRefused(f"there is no copy at {held} to put back") from None
    if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
        raise UpdateRefused(f"{held} is not a plain file this user owns")
    if _sha256(held) != sha256:
        raise UpdateRefused(f"{held} is not the copy this update made (its sha256 differs): it was changed while the new version ran")
    carried = 0
    # The carry is made in memory, then written over `db` in one backup call: no second file to leave behind.
    with contextlib.closing(sqlite3.connect(":memory:")) as into:
        with contextlib.closing(sqlite3.connect(f"file:{held}?mode=ro", uri=True)) as source:
            source.backup(into)
        spent: list = []
        if db.is_file():
            with contextlib.closing(sqlite3.connect(f"file:{db}?mode=ro", uri=True)) as failed:
                failed.row_factory = sqlite3.Row
                spent = _spent(failed)
        has_stamp = "spent_at" in {row[1] for row in into.execute("PRAGMA table_info(approvals)")}
        with into:
            for row in spent if has_stamp else []:
                # The same card: its id AND its run, so an id the copy gave another card is never stamped.
                carried += into.execute("UPDATE approvals SET spent_at = ?, spent_by = ? WHERE id = ? AND trace_id IS ? AND spent_at IS NULL",
                                        (row["spent_at"], row["spent_by"], row["id"], row["trace_id"])).rowcount
        with contextlib.closing(sqlite3.connect(db)) as live:
            into.backup(live)
    return carried
