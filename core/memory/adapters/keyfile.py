"""The search-key sidecars: `.keys/<note>.json`, `{claim_id: [key, ...]}`, other words a note's claims are found by.

Derived: written by `keys`, read by the index into `claim_keys_fts`, deletable and remade. Never a note
(`store.walk` skips dot paths). Written through `safe_write`, so the trail and `revert` cover it; a
missing or foreign file reads as no keys.
"""

from __future__ import annotations

import json
import sqlite3

from core.memory.adapters import folder
from core.memory.adapters import safe_write as sw
from core.memory.adapters import store
from core.memory.adapters import writes as writes_mod

__all__ = ["KEYS_DIR", "ACTOR", "path_for", "read", "write", "notes", "remove"]

#: The folder the sidecars live under, beside the notes.
KEYS_DIR = ".keys"
#: Who writes a sidecar: the keys pass rides the curation job.
ACTOR = "curation"


def path_for(note: str) -> str:
    """`.keys/<note without .md>.json`: `MEMORY.md` is `.keys/MEMORY.json`, `people/dana.md` is `.keys/people/dana.json`."""
    stem = note[:-3] if note.casefold().endswith(".md") else note
    return f"{KEYS_DIR}/{stem}.json"


def read(note: str) -> dict[str, list[str]]:
    """The note's sidecar as `{claim_id: [keys]}`; {} when there is none or it is not this module's shape."""
    try:
        raw = store.resolve(path_for(note)).read_text(encoding="utf-8")
        found = json.loads(raw)
    except (OSError, ValueError, store.OutsideFolder):
        return {}
    if not isinstance(found, dict):
        return {}
    return {str(cid): [str(k) for k in keys if isinstance(k, str)] for cid, keys in found.items() if isinstance(keys, list)}


def write(conn: sqlite3.Connection | None, note: str, keys: dict[str, list[str]], *, trace_id: str) -> str:
    """Replace the sidecar with sorted `keys` and re-index the note; the audit id, or `sw.Diverged`."""
    relative = path_for(note)
    expected, _block, _body = sw.read_for_write(relative)
    body = json.dumps({cid: list(keys[cid]) for cid in sorted(keys)}, ensure_ascii=False, indent=1) + "\n"
    receipt = sw.safe_write(relative, expected_sha256=expected, body=body, trace_id=trace_id, actor=ACTOR)
    folder.settle(conn, note)       # the write trail folded, and the note indexed again with these keys
    return receipt.audit_id


def notes() -> list[str]:
    """The note each sidecar on disk belongs to (`path_for` read back), sorted."""
    base = store.root().resolve() / KEYS_DIR
    if not base.is_dir():
        return []
    return sorted(f"{p.relative_to(base).as_posix()[:-len('.json')]}.md" for p in base.rglob("*.json") if not p.name.startswith(("_", ".")))


def remove(conn: sqlite3.Connection | None, note: str, *, trace_id: str) -> str:
    """Delete the note's sidecar (its note is gone), through `safe_delete` so the trail holds it; the audit id, or "" when there was none."""
    relative = path_for(note)
    expected, _block, _body = sw.read_for_write(relative)
    if expected == sw.NEW_FILE:
        return ""
    receipt = sw.safe_delete(relative, expected_sha256=expected, trace_id=trace_id, actor=ACTOR)
    if conn is not None:
        writes_mod.ingest_memory_writes(conn)
    return receipt.audit_id
