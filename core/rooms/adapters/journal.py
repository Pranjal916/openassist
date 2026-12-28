"""The `rooms` audit log: the broker's own sqlite file, a row per room (start to stop) and per built image (request and key).

Callers cannot reach it. It also holds egress and calls (`egressdb.py`).
"""

from __future__ import annotations

import json
import secrets
import sqlite3
import threading
from pathlib import Path
from typing import Any

from core.rooms.adapters.egressdb import CALLS, EGRESS, INDEXES, TRACES, SqliteEgress
from core.rooms.domain.record import Refusal, RoomRecord
from core.util import shape

__all__ = ["FILE", "SqliteJournal"]

FILE = "rooms.db"
#: `PRAGMA user_version`: a column change is a `_migrate` step and a bump, never a `SCHEMA` edit alone.
VERSION = 10
#: Version 4 dropped the old `secret_mode` column, so a broker still writing it refuses the file.
COLUMNS = "room, digest, image, mounts, network, hosts, started, stopped, exit_code, secrets, plugin, trace, runtime, lan"
SCHEMA = """CREATE TABLE IF NOT EXISTS rooms (
    room TEXT PRIMARY KEY, digest TEXT NOT NULL, image TEXT NOT NULL, mounts TEXT NOT NULL,
    network TEXT, hosts TEXT NOT NULL DEFAULT '[]', started REAL NOT NULL, stopped REAL, exit_code INTEGER,
    secrets TEXT NOT NULL DEFAULT '[]', plugin TEXT NOT NULL DEFAULT '', trace TEXT NOT NULL DEFAULT '',
    runtime TEXT NOT NULL DEFAULT 'runc', lan TEXT NOT NULL DEFAULT '[]', unreadable INTEGER NOT NULL DEFAULT 0)"""
META = "CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)"
#: Which image a build became: the request it was built for (`image.request_id`) and the key it is tagged under.
BUILDS = "CREATE TABLE IF NOT EXISTS builds (request TEXT PRIMARY KEY, key TEXT NOT NULL)"
#: What the broker found in an image it holds, by the key it is tagged under: whether it has a `/bin/sh` (`gate.shell_in`).
IMAGES = "CREATE TABLE IF NOT EXISTS images (key TEXT PRIMARY KEY, shell INTEGER NOT NULL)"
#: Keys this broker tagged on images the engine did not hold: only these are ours to remove, as engines are shared.
MADE = "CREATE TABLE IF NOT EXISTS made (key TEXT PRIMARY KEY)"
#: Why a plugin's last start was refused: one row per plugin, replaced by the next refusal and deleted by a start that succeeds.
REFUSALS = ("CREATE TABLE IF NOT EXISTS refusals (plugin TEXT PRIMARY KEY, at REAL NOT NULL, code TEXT NOT NULL, "
            "sentence TEXT NOT NULL)")


def _record(row: tuple[Any, ...]) -> RoomRecord:
    room, digest, image, mounts, network, hosts, started, stopped, code, secrets, plugin, trace, runtime, lan = row
    return RoomRecord(room, digest, image, tuple(json.loads(mounts)), network, tuple(json.loads(hosts)),
                      started, stopped, code, tuple(json.loads(secrets)), plugin, trace, runtime, tuple(json.loads(lan)))


def _migrate(db: sqlite3.Connection) -> None:
    (found,) = db.execute("PRAGMA user_version").fetchone()
    if found > VERSION:
        raise RuntimeError(f"rooms.db is version {found}, newer than this broker's {VERSION}")
    db.execute(SCHEMA)
    db.execute(META)
    db.execute(BUILDS)
    db.execute(IMAGES)
    db.execute(REFUSALS)
    db.execute(MADE)
    held = {row[1] for row in db.execute("PRAGMA table_info(rooms)")}
    for column, step, default in (("hosts", 1, "'[]'"), ("secrets", 2, "'[]'"), ("plugin", 3, "''"), ("trace", 3, "''"),
                                  ("runtime", 4, "'runc'"), ("lan", 8, "'[]'")):
        if found < step and column not in held:
            db.execute(f"ALTER TABLE rooms ADD COLUMN {column} TEXT NOT NULL DEFAULT {default}")
    if found < 9 and "unreadable" not in held:         # the lines of a room's proxy that were not what smokescreen writes (`egressdb.py`)
        db.execute("ALTER TABLE rooms ADD COLUMN unreadable INTEGER NOT NULL DEFAULT 0")
    for statement in (EGRESS, CALLS, TRACES, *INDEXES):
        db.execute(statement)
    db.execute(f"PRAGMA user_version = {VERSION}")


class SqliteJournal:
    def __init__(self, directory: Path) -> None:
        shape.ensure_folder(directory)
        # One connection shared by the request threads; the lock is what makes that safe.
        self._db = sqlite3.connect(directory / FILE, check_same_thread=False, isolation_level=None)
        self._lock = threading.Lock()
        _migrate(self._db)
        self.egress = SqliteEgress(self._db, self._lock)
        self.owner = self._owner()

    def _owner(self) -> str:
        """This file's broker id, minted once and labelled on everything it makes, so a sweep never removes another broker's
        rooms on a shared engine."""
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO meta (key, value) VALUES ('owner', ?)", (secrets.token_hex(8),))
            (owner,) = self._db.execute("SELECT value FROM meta WHERE key = 'owner'").fetchone()
        return str(owner)

    def opened(self, record: RoomRecord) -> None:
        with self._lock:
            self._db.execute(
                f"INSERT INTO rooms ({COLUMNS}) VALUES (?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?, ?)",
                (record.room, record.digest, record.image, json.dumps(record.mounts),
                 record.network, json.dumps(record.hosts), record.started, json.dumps(record.secrets),
                 record.plugin, record.trace, record.runtime, json.dumps(record.lan)))

    def closed(self, room: str, exit_code: int | None, stopped: float) -> None:
        """Completes the row once: a second close of the same room changes nothing."""
        with self._lock:
            self._db.execute("UPDATE rooms SET stopped = ?, exit_code = ? "
                             "WHERE room = ? AND stopped IS NULL", (stopped, exit_code, room))

    def retraced(self, room: str, trace: str, at: float) -> None:
        """A kept room joined by its chat's next turn at `at`: its calls are that trace's from now (`room_calls` keeps each call's own), and what
        crossed between calls is the trace's that held the room then (`room_traces`)."""
        with self._lock:
            if self._db.execute("SELECT 1 FROM rooms WHERE room = ? AND stopped IS NULL AND trace != ?", (room, trace)).fetchone() is None:
                return
            self.egress.retraced(room, trace, int(at * 1000))
            self._db.execute("UPDATE rooms SET trace = ? WHERE room = ? AND stopped IS NULL", (trace, room))

    def get(self, room: str) -> RoomRecord | None:
        with self._lock:
            row = self._db.execute(f"SELECT {COLUMNS} FROM rooms WHERE room = ?", (room,)).fetchone()
        return None if row is None else _record(row)

    def live(self) -> list[RoomRecord]:
        with self._lock:
            rows = self._db.execute(f"SELECT {COLUMNS} FROM rooms WHERE stopped IS NULL "
                                    "ORDER BY started").fetchall()
        return [_record(row) for row in rows]

    def prune(self, stopped_before: float) -> None:
        """Forget rooms that stopped, and refusals that were kept, before the cutoff."""
        with self._lock:
            self._db.execute("DELETE FROM rooms WHERE stopped < ?", (stopped_before,))
            self._db.execute("DELETE FROM refusals WHERE at < ?", (stopped_before,))
        self.egress.prune(int(stopped_before * 1000))

    def built(self, request: str, key: str) -> None:
        """Record that the build of this request (`image.request_id`) is the image under this key, replacing an earlier row."""
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO builds (request, key) VALUES (?, ?)", (request, key))

    def built_key(self, request: str) -> str | None:
        with self._lock:
            row = self._db.execute("SELECT key FROM builds WHERE request = ?", (request,)).fetchone()
        return None if row is None else str(row[0])

    def unbuilt(self, key: str) -> None:
        """Forget every request whose image has this key, and what was found in it: the image is gone."""
        with self._lock:
            self._db.execute("DELETE FROM builds WHERE key = ?", (key,))
            self._db.execute("DELETE FROM images WHERE key = ?", (key,))
            self._db.execute("DELETE FROM made WHERE key = ?", (key,))

    def made(self, key: str) -> None:
        """Record that this broker made the image under this key: it tagged an image the engine did not hold under it before."""
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO made (key) VALUES (?)", (key,))

    def made_here(self, key: str) -> bool:
        """Whether this broker made the image under this key (`made`), and so may remove it."""
        with self._lock:
            return self._db.execute("SELECT 1 FROM made WHERE key = ?", (key,)).fetchone() is not None

    def unmade(self, gone: set[str] | frozenset[str]) -> None:
        """Forget that this broker made these keys: the engine no longer holds them, so whoever pulls one again made it."""
        with self._lock:
            self._db.executemany("DELETE FROM made WHERE key = ?", [(key,) for key in gone])

    def made_keys(self) -> frozenset[str]:
        with self._lock:
            return frozenset(str(row[0]) for row in self._db.execute("SELECT key FROM made"))

    def noted(self, key: str) -> bool:
        """Whether a one-time pass of this name completed (`note`)."""
        with self._lock:
            return self._db.execute("SELECT 1 FROM meta WHERE key = ?", (f"done:{key}",)).fetchone() is not None

    def note(self, key: str) -> None:
        """Keep that a one-time pass of this name completed: a row of `meta`, so no format changes."""
        with self._lock:
            self._db.execute("INSERT OR IGNORE INTO meta (key, value) VALUES (?, '1')", (f"done:{key}",))

    def imaged(self, key: str, *, shell: bool) -> None:
        """Record what the broker found in the image under this key: whether it has a `/bin/sh`. The broker's own finding, never a label's."""
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO images (key, shell) VALUES (?, ?)", (key, int(shell)))

    def has_shell(self, key: str) -> bool | None:
        """None for an image the broker never looked in."""
        with self._lock:
            row = self._db.execute("SELECT shell FROM images WHERE key = ?", (key,)).fetchone()
        return None if row is None else bool(row[0])

    def refused(self, refusal: Refusal) -> None:
        """Keep why this plugin's last start was refused, replacing an earlier refusal of it."""
        with self._lock:
            self._db.execute("INSERT OR REPLACE INTO refusals (plugin, at, code, sentence) VALUES (?, ?, ?, ?)",
                             (refusal.plugin, refusal.at, refusal.code, refusal.sentence))

    def cleared(self, plugin: str) -> None:
        """Forget the plugin's refusal: a start of its room succeeded."""
        with self._lock:
            self._db.execute("DELETE FROM refusals WHERE plugin = ?", (plugin,))

    def refusal(self, plugin: str) -> Refusal | None:
        with self._lock:
            row = self._db.execute("SELECT plugin, at, code, sentence FROM refusals WHERE plugin = ?", (plugin,)).fetchone()
        return None if row is None else Refusal(*row)
