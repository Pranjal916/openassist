"""Folders over conversations — a place to put things, and nothing more than that.

Asked for months before it was built, which is the only part of that history worth carrying
here: the shape below is the one a person who has been filing conversations by hand for
months would recognise, not the one that was quickest to add. See migration
057 for why a folder is a table and not a `sessions.folder TEXT` column (the empty folder is
the whole argument). It is emphatically not a brain: a brain is a policy boundary the gateway
enforces, and this is a label on a list.

ITS OWN MODULE, not two hundred more lines of `sessions.py`, which crossed the 800-line
module ceiling the moment these landed in it. The seam is real rather than arithmetic: every
function here is about the CONTAINER, and everything left in `sessions.py` is about what is
inside one. The dependency points one way — `sessions` has never heard of folders except for the
column on its own row and the two arguments its `listing()` takes, and this module has never
heard of `sessions` either. That second half is deliberate and cost one signature: writes
here return a BOOLEAN rather than the row they touched, the way `delete`, `delete_folder` and
`set_head` already do, so nothing here needs to read a `Session` back. A module that imports
`sessions` to hand one back would join the import component `sessions` sits in — 80 modules
that can only be reasoned about together — to return an object its one caller re-reads
anyway.
"""

from __future__ import annotations

import sqlite3

from core.types import now_ms

__all__ = ["MAX_NAME", "NameTaken", "folders", "folder", "create_folder", "rename_folder", "delete_folder",
           "file_session"]

#: The longest a folder's name may be: it is one line in a narrow pane. A longer one is refused and said, never quietly cut.
MAX_NAME = 60


class NameTaken(ValueError):
    """Renaming onto the name another folder has (ignoring case): names are unique, so the rename is refused and the other folder is left as it was."""


def _clean(name: str) -> str:
    """A folder's name as it is kept: whitespace as one space, no control character. `ValueError` for none at all or one over `MAX_NAME`."""
    said = " ".join("".join(ch if ch.isprintable() else " " for ch in name).split())
    if not said:
        raise ValueError("a folder needs a name")
    if len(said) > MAX_NAME:
        raise ValueError(f"a folder's name is at most {MAX_NAME} characters")
    return said




def folders(conn: sqlite3.Connection) -> list[dict]:
    """Every folder with how many of HIS conversations are in it.

    The count is the same population the rail lists — not archived, spoken in, not the
    machine's own work — because a count that disagrees with what expanding shows is worse
    than no count: it is a number that says a folder has something in it and then opens on
    nothing. Empty folders are still listed. A folder with nothing in it is a folder
    somebody made a minute ago, and hiding it is how a person concludes that making one did
    not work.

    Ordered by name, which is the only ordering a person can predict. Recency would move a
    folder every time it was used, and the whole point of a container is that it stays where
    you put it.
    """
    rows = conn.execute(
        "SELECT f.id, f.name, f.created_ms, f.updated_ms, "
        "  (SELECT COUNT(*) FROM sessions s WHERE s.folder_id = f.id AND s.archived = 0 "
        "     AND COALESCE(s.overhead, 0) = 0 "
        "     AND (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) > 0"
        "  ) AS conversations "
        "FROM folders f ORDER BY f.name COLLATE NOCASE").fetchall()
    return [dict(r) for r in rows]


def folder(conn: sqlite3.Connection, folder_id: int) -> dict | None:
    for one in folders(conn):
        if one["id"] == folder_id:
            return one
    return None


def create_folder(conn: sqlite3.Connection, name: str) -> dict:
    """Make a folder, or hand back the one that already has this name.

    IDEMPOTENT ON PURPOSE, and this is a decision rather than a shortcut. The place a folder
    is usually made is the move menu — "put this conversation somewhere new" — and there,
    typing a name that already exists means "the one I already have", every time. Refusing
    with a conflict would be technically honest and would stop the gesture the owner was
    halfway through for no gain: he wanted the conversation filed under that name, and it
    is. Case-insensitive because the unique index is (migration 057).
    """
    said = _clean(name)
    found = conn.execute("SELECT id FROM folders WHERE name = ? COLLATE NOCASE",
                         (said,)).fetchone()
    if found is not None:
        existing = folder(conn, int(found["id"]))
        assert existing is not None      # it was there one statement ago
        return existing
    at = now_ms()
    try:
        with conn:
            cur = conn.execute(
                "INSERT INTO folders (name, created_ms, updated_ms) VALUES (?,?,?)",
                (said, at, at))
    except sqlite3.IntegrityError:
        # LOST THE RACE, which is the same answer as having won it. The SELECT above and
        # this INSERT are two statements, so a second writer can land between them — and
        # the unique index is what makes that safe rather than what makes it fail. Re-read
        # and hand back the folder that exists, because "the folder called Work" is what
        # the caller asked for and there is now exactly one.
        found = conn.execute("SELECT id FROM folders WHERE name = ? COLLATE NOCASE",
                             (said,)).fetchone()
        if found is None:
            raise
        existing = folder(conn, int(found["id"]))
        assert existing is not None
        return existing
    made = folder(conn, int(cur.lastrowid or 0))
    assert made is not None
    return made


def rename_folder(conn: sqlite3.Connection, folder_id: int, name: str) -> dict | None:
    """The folder under its new name, or None when there is no such folder. `NameTaken` when another folder has that name; `ValueError` for none or a long one."""
    said = _clean(name)
    if folder(conn, folder_id) is None:
        return None
    other = conn.execute("SELECT 1 FROM folders WHERE name = ? COLLATE NOCASE AND id != ?", (said, folder_id)).fetchone()
    if other is not None:
        raise NameTaken(f"another folder is already called {said}")
    with conn:
        conn.execute("UPDATE folders SET name = ?, updated_ms = ? WHERE id = ?",
                     (said, now_ms(), folder_id))
    return folder(conn, folder_id)


def delete_folder(conn: sqlite3.Connection, folder_id: int) -> bool:
    """Remove the folder. THE CONVERSATIONS STAY, unfiled.

    Explicitly, in the same transaction, rather than leaning on the schema's
    `ON DELETE SET NULL`: that action only fires while `PRAGMA foreign_keys` is on, and
    whether the owner's chat history survives deleting a folder must not depend on a pragma
    set somewhere else. The constraint stays as a backstop; this is the mechanism.
    """
    with conn:
        conn.execute("UPDATE sessions SET folder_id = NULL WHERE folder_id = ?", (folder_id,))
        cur = conn.execute("DELETE FROM folders WHERE id = ?", (folder_id,))
    return cur.rowcount > 0


def file_session(conn: sqlite3.Connection, session_id: str,
                 folder_id: int | None) -> bool:
    """Put a conversation in a folder, or take it out of one (`None`). False if there is no
    such conversation.

    **`sessions.updated_ms` does not move**, and that is the whole subtlety. Every other
    write in this module touches it, because every other write is something happening IN the
    conversation. Filing is something happening TO it, and the list is ordered by
    `updated_ms` — so touching it here would jump a conversation from last month to the top
    of the list for the crime of being put away, which is the opposite of what filing is
    for.

    The FOLDERS move instead — both of them, the one it left and the one it arrived in —
    because `reads.revisions` fingerprints them, which is how a second tab notices a move
    that changed no session row it can see.
    """
    row = conn.execute("SELECT folder_id FROM sessions WHERE id = ?", (session_id,)).fetchone()
    if row is None:
        return False
    at = now_ms()
    touched = [one for one in (row["folder_id"], folder_id) if one is not None]
    with conn:
        conn.execute("UPDATE sessions SET folder_id = ? WHERE id = ?", (folder_id, session_id))
        for one in touched:
            conn.execute("UPDATE folders SET updated_ms = ? WHERE id = ?", (at, one))
    return True
