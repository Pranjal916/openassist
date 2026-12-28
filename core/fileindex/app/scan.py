"""One bounded step of indexing, run by the scheduler on an idle tick.

One call into the Files plugin's room: list a stale folder, else read a batch of unread files, else reread the
oldest. Metadata first. Nothing walks a disk; only an Allow read tool is called. File text is a stranger's:
searched and shown as excerpts, read by no model, secret lines dropped; only `model.readable` kinds are read.
"""

from __future__ import annotations

from collections.abc import Callable

from core.fileindex.domain import parse
from core.fileindex.domain.exclude import DEFAULTS
from core.fileindex.domain.model import LIST_TOOL, READ_TOOL
from core.fileindex.ports import Files, Folders, Index

__all__ = ["BATCH", "GIVE_UP", "RETRY_SIZES", "REREAD_MS", "TREE_MS", "patterns", "step"]

#: A folder is listed again this long after its last good listing; a failed one, or one the tool is off for, sooner.
TREE_MS = 6 * 3600 * 1000
RETRY_MS = 10 * 60 * 1000
OFF_RETRY_MS = 60 * 1000
#: A file that was read is read again after this long, oldest first, so an edit reaches the index within a day.
REREAD_MS = 24 * 3600 * 1000
BATCH = 20
#: Batch sizes by past failures: a lost batch is retried smaller, then singly, so one bad file costs few reads.
RETRY_SIZES = (BATCH, 4, 1)
GIVE_UP = 2


def patterns(index: Index) -> tuple[str, ...]:
    """What is never indexed: the shipped patterns, then the owner's."""
    return (*DEFAULTS, *index.own_patterns())


def step(plugin: str, folders: Folders, files: Files, index: Index, is_secret: Callable[[str], bool], now: int) -> str | None:
    """Do the next unit of work and say what it was, or None when there is none. `StoreError` when the index or the folders cannot be read."""
    given = folders.given(plugin)
    index.sync(plugin, given)
    if not given:
        return None
    due = index.due_tree(plugin, now - TREE_MS)
    if due is not None:
        if off := files.standing(LIST_TOOL):
            index.tree_failed(due, off, now - TREE_MS + OFF_RETRY_MS)
            return None
        listing = files.tree(due.room_path, patterns(index))
        if listing.files is None:
            index.tree_failed(due, listing.says, now - TREE_MS + RETRY_MS)
            return f"{due.host_dir}: not listed ({listing.says})"
        index.put_tree(due, listing.files, now)
        return f"{due.host_dir}: {len(listing.files)} files listed"
    if files.standing(READ_TOOL):
        return None
    batch = index.pending(plugin, now - REREAD_MS, BATCH)
    if not batch:
        return None
    tried = batch[0].attempts
    batch = [one for one in batch if one.attempts == tried][:RETRY_SIZES[min(tried, len(RETRY_SIZES) - 1)]]
    reading = files.read([one.path for one in batch])
    done = 0
    for one in batch:
        text = reading.texts.get(one.path) if reading.texts is not None else None
        if text is None:
            says = reading.says or "The file could not be read: it may be too large for one read, or not text."
            index.put_failure(one.id, says, give_up=len(batch) == 1 and one.attempts + 1 >= GIVE_UP)
        else:
            index.put_text(one.id, parse.kept(text, is_secret), now)
            done += 1
    return f"{done} of {len(batch)} files read"
