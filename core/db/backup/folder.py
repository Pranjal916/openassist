"""The folder the owner mounted for backups: `OPENASSIST_BACKUP_DIR`, bound in by the owner's compose file.
The console has no route out, so this folder is the whole of where a backup goes.

A name is checked against the backup file shape before it reaches the disk, so no name can leave the
folder."""

from __future__ import annotations

import contextlib
import os
from dataclasses import dataclass
from pathlib import Path
from typing import BinaryIO

from core.db.backup.archive import NAME

__all__ = ["ENV", "Entry", "FolderError", "MountedFolder"]


class FolderError(RuntimeError):
    """The folder is not there, cannot be written or cannot be read. The sentence is the owner's."""


@dataclass(frozen=True)
class Entry:
    """A file in the folder: its name, its size in bytes and when it was last written (epoch seconds)."""

    name: str
    size: int
    at: float

ENV = "OPENASSIST_BACKUP_DIR"
NOTES = frozenset({".restore-staged.json"})


class MountedFolder:
    def __init__(self, path: str | None) -> None:
        self._path = Path(path) if path else None

    def unavailable(self) -> str | None:
        if self._path is None:
            return f"No backup folder is set up. Mount a folder of this machine into the console service and name where it is mounted with {ENV}."
        if not self._path.is_dir():
            return f"The backup folder is not there: {self._path} is not a folder in the console. Mount it, then try again."
        if not os.access(self._path, os.W_OK | os.X_OK):
            return f"The backup folder cannot be written: {self._path} is mounted read-only or not for the console's user."
        return None

    def _here(self, name: str) -> Path:
        if self._path is None or not NAME.fullmatch(name):
            raise FolderError("That is not the name of a backup file.")
        return self._path / name

    def entries(self) -> list[Entry]:
        if self._path is None or not self._path.is_dir():
            return []
        try:
            found = []
            for item in os.scandir(self._path):
                if NAME.fullmatch(item.name) and item.is_file(follow_symlinks=False):
                    stat = item.stat(follow_symlinks=False)
                    found.append(Entry(item.name, stat.st_size, stat.st_mtime))
        except OSError as exc:
            raise FolderError(f"The backup folder could not be read: {exc.strerror or type(exc).__name__}.") from None
        return sorted(found, key=lambda e: (-e.at, e.name))

    def create(self, name: str) -> BinaryIO:
        target = self._here(name)
        try:
            fd = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        except FileExistsError:
            raise FolderError("A backup of that second is already there. Try again in a moment.") from None
        except OSError as exc:
            raise FolderError(f"The backup file could not be made: {exc.strerror or type(exc).__name__}.") from None
        return os.fdopen(fd, "wb")

    def open(self, name: str) -> BinaryIO:
        target = self._here(name)
        try:
            if target.is_symlink():
                raise FolderError("That file is not in the folder.")
            return target.open("rb")
        except OSError:
            raise FolderError("That file is not in the folder.") from None

    def remove(self, name: str) -> None:
        with contextlib.suppress(OSError, FolderError):
            self._here(name).unlink(missing_ok=True)

    def _note(self, name: str) -> Path:
        if self._path is None or name not in NOTES:
            raise FolderError("That is not a note this folder keeps.")
        return self._path / name

    def read_note(self, name: str) -> bytes | None:
        try:
            return self._note(name).read_bytes()
        except (OSError, FolderError):
            return None

    def write_note(self, name: str, data: bytes) -> None:
        target = self._note(name)
        scratch = target.with_name(f"{target.name}.new")
        try:
            fd = os.open(scratch, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(fd, "wb") as out:
                out.write(data)
            scratch.replace(target)
        except OSError as exc:
            raise FolderError(f"The record of what was staged could not be kept: {exc.strerror or type(exc).__name__}.") from None

    def drop_note(self, name: str) -> None:
        with contextlib.suppress(OSError, FolderError):
            self._note(name).unlink(missing_ok=True)
