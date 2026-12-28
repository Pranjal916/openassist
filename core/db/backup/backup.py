"""`POST /backup`: seal the notes, their write trail and the approved rules into one file in the mounted
folder.

Streamed, never held whole; owner-only and refused if the name is taken; removed if it fails half way. The
passphrase is written nowhere."""

from __future__ import annotations

import tarfile
from contextlib import closing
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from core.db.backup.archive import NEVER, VOLUMES, filename
from core.db.backup.seal import MIN_PASSPHRASE, Sealer
from core.db.backup.folder import FolderError, MountedFolder
from core.db.backup.volumes import DiskVolumes

__all__ = ["Made", "last_at", "make"]


@dataclass(frozen=True)
class Made:
    name: str
    bytes: int
    #: Files archived, by volume.
    files: dict[str, int]
    at: float


class _Open:
    """What `TarFile.gettarinfo` asks of a file it is not given a path to: a descriptor to measure and a name. The measuring is of the open entry (`fstat`), not of a path."""

    def __init__(self, fd: int, name: str) -> None:
        self._fd, self.name = fd, name

    def fileno(self) -> int:
        return self._fd


class _Sealed:
    """What the archive writes to: each chunk is sealed on its way to the file."""

    def __init__(self, sink, sealer: Sealer) -> None:  # noqa: ANN001
        self._sink, self._sealer, self.bytes = sink, sealer, 0
        self._put(sealer.header())

    def _put(self, data: bytes) -> None:
        self._sink.write(data)
        self.bytes += len(data)

    def write(self, data: bytes) -> int:
        self._put(self._sealer.update(data))
        return len(data)

    def finish(self) -> None:
        self._put(self._sealer.finish())


def make(folder: MountedFolder, volumes: DiskVolumes, passphrase: str, label: str, now: float) -> Made:
    """The backup made now. `ValueError` with the owner's sentence for a passphrase that is too short or a volume that cannot be read; `FolderError` for the folder."""
    if len(passphrase) < MIN_PASSPHRASE:
        raise ValueError(f"The passphrase is {MIN_PASSPHRASE} characters or more: it is all that stands between this file and whoever finds it.")
    if (why := folder.unavailable()) is not None:
        raise FolderError(why)
    roots = volumes.roots()
    if missing := [v for v in VOLUMES if v not in roots]:
        raise ValueError(f"Not backed up: the {', '.join(missing)} folder is not here to read.")
    name = filename(label, datetime.fromtimestamp(now, UTC))
    counts = dict.fromkeys(VOLUMES, 0)
    sink = folder.create(name)
    try:
        with sink:
            out = _Sealed(sink, Sealer(passphrase))
            with tarfile.open(fileobj=out, mode="w|", format=tarfile.GNU_FORMAT) as archive:  # type: ignore[call-overload]
                for volume in VOLUMES:
                    # Read from the open entry the volume handed out, never by name again: the notes are the
                    # agent's to write, and a name looked up twice can be a different file (a link) the second
                    # time.
                    with closing(volumes.files(volume)) as members:
                        for arc, fd in members:
                            if arc in NEVER:
                                continue
                            info = archive.gettarinfo(arcname=arc, fileobj=_Open(fd, arc))  # type: ignore[arg-type]
                            if info.isreg():
                                counts[volume] += 1
                                with open(fd, "rb", closefd=False) as handle:
                                    archive.addfile(info, handle)
                            else:
                                archive.addfile(info)
            out.finish()
    except (OSError, tarfile.TarError) as exc:
        folder.remove(name)
        why = exc.strerror if isinstance(exc, OSError) and exc.strerror else type(exc).__name__
        raise FolderError(f"The backup did not finish and was removed: {why}. Nothing else was changed.") from None
    except BaseException:
        folder.remove(name)
        raise
    return Made(name, out.bytes, counts, now)


def last_at(folder: MountedFolder, stamp: Path) -> float | None:
    """When the newest backup this console knows of was made: the newest file of the folder, or `stamp` (`archive.LAST`), whichever is later.
    `FolderError` when the folder is there and cannot be read."""
    try:
        stamped = [float(stamp.read_text(encoding="utf-8").strip())]
    except (OSError, ValueError):
        stamped = []
    return max([e.at for e in folder.entries()] + stamped, default=None)
