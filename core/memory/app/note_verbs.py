"""`delete_note` and `move_note`: the model's two whole-note verbs, each held for a tap.

Both names sit on `config/policy.json`'s `irreversible_tools`, so these handlers run only
after the owner approved the exact card; invoking them at all is the fact `HEAD_EDIT_ACTOR`
records for `memory_edit_head` (`core/memory/adapters/looptools.py`), and the same actor is stamped here.
Neither touches a head file (`MEMORY.md`, `PERSONA.md`) or `sources/`, and neither leaves
the run's own namespace. Every removal and move is one trace, so `revert_trace` undoes it.
"""

from __future__ import annotations

import sqlite3

from core.memory.adapters import folder
from core.memory.adapters import safe_write as sw
from core.memory.adapters import store
from core.types import MEMORY_NS, FailedAnswer

__all__ = ["delete_note", "move_note", "NOTE_VERB_ACTOR"]

#: The actor both verbs stamp: the handler only runs once the owner tapped approve.
NOTE_VERB_ACTOR = "owner:approved"


def _canonical(name: str, raw: object) -> str | FailedAnswer:
    path = str(raw or "").strip()
    if not path:
        return FailedAnswer(f"{name} needs a path.", "malformed_call")
    try:
        return folder.verb_path(path)
    except store.OutsideFolder as exc:
        return FailedAnswer(f"Denied: {exc}", "not_run")
    except folder.MemoryFileRefused as exc:
        return FailedAnswer(f"Refused: {exc}. Nothing was changed.", "not_run")


def delete_note(conn: sqlite3.Connection, args: dict, *, trace_id: str) -> str:
    """Remove one note outright, against the sha read an instant before."""
    path = _canonical("delete_note", args.get("path"))
    if isinstance(path, FailedAnswer):
        return path
    expected, _block, _body = sw.read_for_write(path)
    if expected == sw.NEW_FILE:
        return FailedAnswer(f"delete_note: no file at {path!r} in the memory folder.",
                            "not_found")
    folder.delete(conn, path, expected_sha256=expected, actor=NOTE_VERB_ACTOR,
                  trace_id=trace_id or "unattributed")
    return f"Removed {path}."


def move_note(conn: sqlite3.Connection, args: dict, *, trace_id: str) -> str:
    """Rename one note inside the memory folder, or refuse and change nothing."""
    to_ns = str(args.get("to_ns") or "").strip()
    if to_ns and to_ns != MEMORY_NS:
        return FailedAnswer(f"Refused: a note stays in the {MEMORY_NS!r} namespace, not "
                            f"{to_ns!r}. Nothing was moved.", "not_run")
    path = _canonical("move_note", args.get("path"))
    if isinstance(path, FailedAnswer):
        return path
    to_path = _canonical("move_note", args.get("to_path"))
    if isinstance(to_path, FailedAnswer):
        return to_path
    try:
        written = folder.move(conn, path, to_path, actor=NOTE_VERB_ACTOR,
                              trace_id=trace_id or "unattributed")
    except FileNotFoundError:
        return FailedAnswer(f"move_note: no file at {path!r} in the memory folder.",
                            "not_found")
    except folder.MemoryFileRefused as exc:
        return FailedAnswer(f"Refused: {exc}. Nothing was moved.", "not_run")
    except folder.MoveIncomplete as exc:
        return FailedAnswer(f"move_note stopped part way: {exc}", "exception")
    return f"Moved {path} to {written.path}."
