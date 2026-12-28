"""Staging a restore: open a file with its passphrase, read it through and say what is in it, stack still up.

`deploy/restore.sh` repeats these checks (through the same `member_ok`) before it stops the stack; checking
here first finds a wrong passphrase or damaged file early. Nothing is restored here: the restore runs with the
stack down. What is kept is a record of what was staged, so the page can later say whether disk matches it.

The record is not sealed, so it holds only sizes, whole-second times and names, never a checksum of a note:
a digest outside the seal would let anyone reading the folder test a guess at a note.
"""

from __future__ import annotations

import json
import tarfile
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from core.db.backup.archive import KNOWN, NAME, member_ok
from core.db.backup.seal import BadSeal, Opener
from core.db.backup.folder import FolderError, MountedFolder

__all__ = ["BAD", "Staged", "Verified", "discard", "stage", "staged", "verify"]

NOTE = ".restore-staged.json"
CHUNK = 1 << 20
#: How many notes are kept to compare with afterwards: the first of the archive's, enough to tell a restore that happened from one that did not.
MAX_CHECKS = 400
BAD = "That passphrase did not open that file, or it is not a backup this build wrote. Nothing was changed."


@dataclass(frozen=True)
class Staged:
    name: str
    at: float
    #: Files and bytes by volume, as the archive holds them.
    volumes: dict[str, dict[str, int]]
    #: `memory/<path>` to (size in bytes, modified time in whole seconds) of what the archive holds there.
    checks: dict[str, tuple[int, int]]
    #: How many of those notes already matched the notes on disk when the file was staged: a restore shows only in what has changed since.
    already: int = 0


@dataclass(frozen=True)
class Verified:
    checked: int
    matched: int
    missing: int
    differ: int


class _Plain:
    """The opened bytes of a sealed file, as a stream the archive reader can pull from."""

    def __init__(self, source: BinaryIO, opener: Opener) -> None:
        self._source, self._opener, self._buffer, self._done = source, opener, bytearray(), False

    def read(self, size: int = -1) -> bytes:
        while not self._done and (size < 0 or len(self._buffer) < size):
            chunk = self._source.read(CHUNK)
            if chunk:
                self._buffer += self._opener.update(chunk)
            else:
                self._buffer += self._opener.finish()
                self._done = True
        take = len(self._buffer) if size < 0 else size
        out = bytes(self._buffer[:take])
        del self._buffer[:take]
        return out


def _read_through(source: BinaryIO, passphrase: str) -> tuple[dict[str, dict[str, int]], dict[str, tuple[int, int]]]:
    held: dict[str, dict[str, int]] = {}
    checks: dict[str, tuple[int, int]] = {}
    plain = _Plain(source, Opener(passphrase))
    with tarfile.open(fileobj=plain, mode="r|") as archive:  # type: ignore[call-overload]
        for member in archive:                  # moving to the next member reads the body of this one: the whole file is opened
            if not member_ok(member.name, member.linkname if member.issym() or member.islnk() else "", hard=member.islnk(), kind=member.type):
                raise ValueError(f"a path outside the volumes: {member.name[:40]!r}")
            top = member.name.split("/")[0]
            counts = held.setdefault(top, {"files": 0, "bytes": 0})
            if not member.isreg():
                continue
            counts["files"] += 1
            counts["bytes"] += member.size
            if top == "memory" and len(checks) < MAX_CHECKS:
                checks[member.name] = (member.size, int(member.mtime))
    plain.read()           # the rest of the file, so the padding is checked: a wrong passphrase mostly shows here
    return held, checks


def stage(folder: MountedFolder, name: str, passphrase: str, now: float, memory: Path | None = None) -> Staged:
    """Read the file through and keep a record of it, with how many of its notes were already on disk as it has them. `ValueError` with `BAD` for anything that does not open as a backup this build wrote; `FolderError` for the folder."""
    if not NAME.fullmatch(name):
        raise ValueError("That is not the name of a backup file.")
    if (why := folder.unavailable()) is not None:
        raise FolderError(why)
    try:
        with folder.open(name) as source:
            held, checks = _read_through(source, passphrase)
    except (BadSeal, tarfile.TarError, EOFError, ValueError, UnicodeError):
        raise ValueError(BAD) from None
    if not held or any(top not in KNOWN for top in held):
        raise ValueError(BAD)
    made = Staged(name, now, held, checks)
    made = Staged(name, now, held, checks, verify(made, memory).matched)
    folder.write_note(NOTE, json.dumps({"name": made.name, "at": made.at, "volumes": made.volumes,
                                       "checks": {k: list(v) for k, v in made.checks.items()}, "already": made.already}).encode())
    return made


def staged(folder: MountedFolder) -> Staged | None:
    """The record of what was last staged, or None when none is kept or it cannot be read as one."""
    raw = folder.read_note(NOTE)
    if raw is None:
        return None
    try:
        body = json.loads(raw)
        name, at, volumes, checks, already = body["name"], body["at"], body["volumes"], body["checks"], body.get("already", 0)
        if not (isinstance(name, str) and isinstance(at, (int, float)) and isinstance(volumes, dict) and isinstance(checks, dict)) or isinstance(already, bool) or not isinstance(already, int):
            return None
        return Staged(name, float(at), {str(k): {"files": int(v["files"]), "bytes": int(v["bytes"])} for k, v in volumes.items()},
                      {str(k): (int(v[0]), int(v[1])) for k, v in checks.items()}, already)
    except (ValueError, KeyError, TypeError, IndexError):
        return None


def discard(folder: MountedFolder) -> None:
    folder.drop_note(NOTE)


def verify(record: Staged, memory: Path | None) -> Verified:
    """How many of the notes whose size and time were kept are, on disk now, what the backup holds: the evidence that a restore ran, since the console cannot see the script. `tar`
    puts back the time a file had when it was archived, so a note the restore wrote has the backup's pair and one written since has its own."""
    matched = missing = differ = 0
    for arc, held in record.checks.items():
        path = memory / arc.removeprefix("memory/") if memory is not None else None
        if path is None or not path.resolve().is_relative_to(memory.resolve()) or not path.is_file():      # type: ignore[union-attr]
            missing += 1
            continue
        try:
            seen = path.stat()
        except OSError:
            missing += 1
            continue
        matched, differ = (matched + 1, differ) if (seen.st_size, int(seen.st_mtime)) == held else (matched, differ + 1)
    return Verified(len(record.checks), matched, missing, differ)
