"""The index in its own SQLite file on the console's volume: folders given, files seen, and text in FTS5.

Derived and rebuildable (invariant 7): a new `SCHEMA` drops every table but the owner's `exclusions`.
"""

from __future__ import annotations

import contextlib
import re
import sqlite3
from collections.abc import Iterator, Sequence
from pathlib import Path

from core.util import shape
from core.fileindex.domain.exclude import DEFAULTS, excluded
from core.fileindex.domain.model import Folder, Kind, State, kind_of, readable
from core.fileindex.ports import Counts, FolderRow, Hit, Pending, Recent, StoreError
from core.types import now_ms
from core.util.fingerprint import sha256_hex

__all__ = ["SCHEMA", "SqliteIndex"]

#: Bump to rebuild the derived tables.
SCHEMA = 1
_DDL = """
CREATE TABLE IF NOT EXISTS exclusions (pattern TEXT PRIMARY KEY, at_ms INTEGER NOT NULL);
CREATE TABLE IF NOT EXISTS folders (
  key TEXT PRIMARY KEY, plugin TEXT NOT NULL, room_path TEXT NOT NULL, host_dir TEXT NOT NULL, mode TEXT NOT NULL,
  tree_ms INTEGER, baseline_ms INTEGER, says TEXT NOT NULL DEFAULT '');
CREATE TABLE IF NOT EXISTS files (
  id INTEGER PRIMARY KEY, folder TEXT NOT NULL REFERENCES folders(key) ON DELETE CASCADE, rel TEXT NOT NULL, name TEXT NOT NULL,
  kind TEXT NOT NULL, state TEXT NOT NULL, says TEXT NOT NULL DEFAULT '', attempts INTEGER NOT NULL DEFAULT 0, initial INTEGER NOT NULL,
  first_ms INTEGER NOT NULL, read_ms INTEGER, changed_ms INTEGER, sha TEXT, UNIQUE (folder, rel));
CREATE INDEX IF NOT EXISTS files_by_state ON files (state, read_ms);
CREATE VIRTUAL TABLE IF NOT EXISTS docs USING fts5 (name, rel, body, tokenize = 'porter unicode61');
"""
_DERIVED = ("docs", "files", "folders")


def _fts(terms: Sequence[str], joiner: str) -> str:
    return f" {joiner} ".join(f'"{t}"*' for t in terms)


class SqliteIndex:
    def __init__(self, path: Path) -> None:
        self._path = path

    @contextlib.contextmanager
    def _open(self) -> Iterator[sqlite3.Connection]:
        try:
            shape.ensure_folder(self._path.parent)
        except OSError as exc:
            raise StoreError(f"the file index could not be read or written ({exc.strerror or type(exc).__name__})") from None
        try:
            conn = sqlite3.connect(self._path, timeout=10)
            try:
                conn.execute("PRAGMA foreign_keys = ON")
                conn.execute("PRAGMA journal_mode = WAL")
                if int(conn.execute("PRAGMA user_version").fetchone()[0]) != SCHEMA:
                    for table in _DERIVED:
                        conn.execute(f"DROP TABLE IF EXISTS {table}")
                    conn.executescript(_DDL)
                    conn.execute(f"PRAGMA user_version = {SCHEMA}")
                else:
                    conn.executescript(_DDL)
                with conn:
                    yield conn
            finally:
                conn.close()
        except sqlite3.Error as exc:
            raise StoreError(f"the file index could not be read or written ({exc})") from None

    # ---------------------------------------------------------------- folders ----

    def sync(self, plugin: str, folders: Sequence[Folder]) -> None:
        with self._open() as db:
            keep = {f.key for f in folders}
            for (key,) in db.execute("SELECT key FROM folders WHERE plugin = ?", (plugin,)).fetchall():
                if key not in keep:
                    db.execute("DELETE FROM docs WHERE rowid IN (SELECT id FROM files WHERE folder = ?)", (key,))
                    db.execute("DELETE FROM folders WHERE key = ?", (key,))
            for f in folders:
                db.execute("INSERT INTO folders (key, plugin, room_path, host_dir, mode) VALUES (?, ?, ?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
                           "host_dir = excluded.host_dir, mode = excluded.mode", (f.key, plugin, f.room_path, f.host_dir, f.mode))

    def folders(self, plugin: str) -> list[FolderRow]:
        with self._open() as db:
            rows = db.execute(
                "SELECT f.plugin, f.room_path, f.host_dir, f.mode, f.tree_ms, f.says, COUNT(x.id), "
                "COALESCE(SUM(x.state <> 'new'), 0) FROM folders f LEFT JOIN files x ON x.folder = f.key WHERE f.plugin = ? GROUP BY f.key ORDER BY f.room_path",
                (plugin,)).fetchall()
        return [FolderRow(Folder(r[0], r[1], r[2], r[3]), r[4], r[5], int(r[6]), int(r[7])) for r in rows]

    def due_tree(self, plugin: str, before_ms: int) -> Folder | None:
        with self._open() as db:
            row = db.execute("SELECT plugin, room_path, host_dir, mode FROM folders WHERE plugin = ? AND (tree_ms IS NULL OR tree_ms < ?) "
                             "ORDER BY COALESCE(tree_ms, 0), room_path LIMIT 1", (plugin, before_ms)).fetchone()
        return Folder(*row) if row else None

    def put_tree(self, folder: Folder, rels: Sequence[str], now: int) -> None:
        with self._open() as db:
            first = db.execute("SELECT baseline_ms FROM folders WHERE key = ?", (folder.key,)).fetchone()
            if first is None:
                return
            initial = 1 if first[0] is None else 0
            have = {r[0]: r[1] for r in db.execute("SELECT rel, id FROM files WHERE folder = ?", (folder.key,))}
            listed = set(rels)
            for rel in rels:
                if rel not in have:
                    name = rel.rpartition("/")[2]
                    kind = kind_of(name)
                    state = State.NEW if readable(kind) else State.LISTED
                    cur = db.execute("INSERT INTO files (folder, rel, name, kind, state, initial, first_ms) VALUES (?, ?, ?, ?, ?, ?, ?)",
                                     (folder.key, rel, name, kind.value, state.value, initial, now))
                    if state is State.LISTED:
                        db.execute("INSERT INTO docs (rowid, name, rel, body) VALUES (?, ?, ?, '')", (cur.lastrowid, name, rel))
            for rel, file_id in have.items():
                if rel not in listed:
                    db.execute("DELETE FROM docs WHERE rowid = ?", (file_id,))
                    db.execute("DELETE FROM files WHERE id = ?", (file_id,))
            db.execute("UPDATE folders SET tree_ms = ?, baseline_ms = COALESCE(baseline_ms, ?), says = '' WHERE key = ?", (now, now, folder.key))

    def tree_failed(self, folder: Folder, says: str, now: int) -> None:
        with self._open() as db:
            db.execute("UPDATE folders SET tree_ms = ?, says = ? WHERE key = ?", (now, says[:400], folder.key))

    # ------------------------------------------------------------------ files ----

    def pending(self, plugin: str, reread_before_ms: int, limit: int) -> list[Pending]:
        with self._open() as db:
            rows = db.execute(
                "SELECT x.id, f.room_path || '/' || x.rel, x.attempts FROM files x JOIN folders f ON f.key = x.folder WHERE f.plugin = ? AND "
                "(x.state = 'new' OR (x.state = 'indexed' AND x.read_ms < ?)) ORDER BY x.state = 'new' DESC, x.attempts, COALESCE(x.read_ms, 0), x.id LIMIT ?",
                (plugin, reread_before_ms, limit)).fetchall()
        return [Pending(int(r[0]), str(r[1]), int(r[2])) for r in rows]

    def put_text(self, file_id: int, text: str, now: int) -> None:
        sha = sha256_hex(text, "ignore")
        with self._open() as db:
            row = db.execute("SELECT name, rel, sha, initial FROM files WHERE id = ?", (file_id,)).fetchone()
            if row is None:
                return
            changed = row[2] is not None and row[2] != sha
            db.execute("DELETE FROM docs WHERE rowid = ?", (file_id,))
            db.execute("INSERT INTO docs (rowid, name, rel, body) VALUES (?, ?, ?, ?)", (file_id, row[0], row[1], text))
            db.execute("UPDATE files SET state = 'indexed', says = '', attempts = 0, read_ms = ?, sha = ?, changed_ms = CASE WHEN ? THEN ? ELSE changed_ms END WHERE id = ?",
                       (now, sha, int(changed), now, file_id))

    def put_failure(self, file_id: int, says: str, give_up: bool) -> None:
        with self._open() as db:
            if give_up:
                db.execute("UPDATE files SET state = 'skipped', says = ?, attempts = attempts + 1 WHERE id = ?", (says[:300], file_id))
                db.execute("DELETE FROM docs WHERE rowid = ?", (file_id,))
                row = db.execute("SELECT name, rel FROM files WHERE id = ?", (file_id,)).fetchone()
                if row:
                    db.execute("INSERT INTO docs (rowid, name, rel, body) VALUES (?, ?, ?, '')", (file_id, row[0], row[1]))
            else:
                db.execute("UPDATE files SET attempts = attempts + 1, says = ? WHERE id = ?", (says[:300], file_id))

    # ----------------------------------------------------------------- search ----

    def search(self, plugin: str, terms: Sequence[str], limit: int) -> list[Hit]:
        if not terms:
            return []
        safe = [re.sub(r'[^\w]', "", t) for t in terms]
        safe = [t for t in safe if t][:12]
        hits: list[Hit] = []
        with self._open() as db:
            for joiner in ("AND", "OR"):
                rows = db.execute(
                    "SELECT x.id, f.host_dir, x.rel, x.name, x.kind, x.state, snippet(docs, 2, '', '', ' … ', 24) FROM docs JOIN files x ON x.id = docs.rowid "
                    "JOIN folders f ON f.key = x.folder WHERE docs MATCH ? AND f.plugin = ? ORDER BY bm25(docs, 4.0, 2.0, 1.0), x.id LIMIT ?",
                    (_fts(safe, joiner), plugin, limit)).fetchall()
                if rows or len(safe) == 1:
                    hits = [Hit(int(r[0]), str(r[1]), str(r[2]), str(r[3]), Kind(r[4]), State(r[5]), str(r[6] or "")) for r in rows]
                    break
        return hits

    # --------------------------------------------------------------- overview ----

    def counts(self, plugin: str) -> Counts:
        with self._open() as db:
            kinds = {str(k): int(n) for k, n in db.execute(
                "SELECT x.kind, COUNT(*) FROM files x JOIN folders f ON f.key = x.folder WHERE f.plugin = ? GROUP BY x.kind", (plugin,))}
            skipped = tuple((str(r[0]), str(r[1]), str(r[2])) for r in db.execute(
                "SELECT f.host_dir, x.rel, x.says FROM files x JOIN folders f ON f.key = x.folder WHERE f.plugin = ? AND x.state = 'skipped' ORDER BY x.id LIMIT 20", (plugin,)))
        return Counts(kinds, skipped)

    def recent(self, plugin: str, limit: int) -> list[Recent]:
        with self._open() as db:
            rows = db.execute(
                "SELECT f.host_dir, x.rel, CASE WHEN x.changed_ms IS NOT NULL AND x.changed_ms > x.first_ms THEN 'changed' ELSE 'new' END, "
                "MAX(x.first_ms, COALESCE(x.changed_ms, 0)) AS at FROM files x JOIN folders f ON f.key = x.folder WHERE f.plugin = ? AND (x.initial = 0 OR x.changed_ms IS NOT NULL) "
                "ORDER BY at DESC, x.id DESC LIMIT ?", (plugin, limit)).fetchall()
        return [Recent(str(r[0]), str(r[1]), str(r[2]), int(r[3])) for r in rows]

    # ------------------------------------------------------------- exclusions ----

    def own_patterns(self) -> list[str]:
        with self._open() as db:
            return [str(r[0]) for r in db.execute("SELECT pattern FROM exclusions ORDER BY at_ms, pattern")]

    def set_own_patterns(self, patterns: Sequence[str]) -> None:
        """Keep these as the owner's patterns and forget every file they cover now, since a failing listing would
        never forget them."""
        at = now_ms()
        own = list(dict.fromkeys(patterns))
        with self._open() as db:
            db.execute("DELETE FROM exclusions")
            db.executemany("INSERT INTO exclusions (pattern, at_ms) VALUES (?, ?)", [(p, at + i) for i, p in enumerate(own)])
            covered = [(int(i),) for i, rel in db.execute("SELECT id, rel FROM files").fetchall() if excluded(str(rel), (*DEFAULTS, *own))]
            db.executemany("DELETE FROM docs WHERE rowid = ?", covered)
            db.executemany("DELETE FROM files WHERE id = ?", covered)
            db.execute("UPDATE folders SET tree_ms = NULL")        # every folder is listed again, so what a listing would have kept out stays out
