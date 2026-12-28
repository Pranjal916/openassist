"""A `file` room's secrets as the uploads that put them on its tmpfs (`engine.py` holds the volumes and the gate they are read by).

Each file is 0400 and the room's, each directory above one the room's too and before what is in it; `/tmp`'s files go first, then
`SECRETS_DIR`'s with the gate's list of exports and, last, the marker the gate waits for, so that everything the gate reads is whole
when it starts the command.
"""

from __future__ import annotations

import io
import posixpath
import tarfile
from collections.abc import Sequence

from core.workload.layout import EXPORTS, READY, TMP_DIR, Delivery, directories
from core.workload.spec import SECRETS_DIR

__all__ = ["uploads"]


def _tar(root: str, entries: Sequence[tuple[str, str]], folder_mode: int, uid: int, gid: int) -> bytes:
    """`entries` (absolute path, content), all below `root`, as a tar for `put_archive(root)` (`folder_mode`: a server writes beside
    its credentials in /tmp)."""
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as tar:
        made: set[str] = set()
        for path, content in entries:
            name = posixpath.relpath(path, root)
            for above in reversed(directories(name)):
                if above not in made:
                    made.add(above)
                    folder = tarfile.TarInfo(above)
                    folder.type, folder.mode, folder.uid, folder.gid = tarfile.DIRTYPE, folder_mode, uid, gid
                    tar.addfile(folder)
            data = content.encode()
            member = tarfile.TarInfo(name)
            member.size, member.mode, member.uid, member.gid = len(data), 0o400, uid, gid
            tar.addfile(member, io.BytesIO(data))
    return archive.getvalue()


def uploads(delivery: Delivery, uid: int, gid: int) -> list[tuple[str, bytes]]:
    """(directory, tar) for `put_archive`, in the order they are to be made."""
    out: list[tuple[str, bytes]] = []
    if tmp := delivery.under(TMP_DIR):
        out.append((TMP_DIR, _tar(TMP_DIR, [(f.path, f.content) for f in tmp], 0o700, uid, gid)))
    entries = [(f.path, f.content) for f in delivery.under(SECRETS_DIR)]
    if delivery.exports:
        entries.append((f"{SECRETS_DIR}/{EXPORTS}", "".join(f"{name} {path}\n" for name, path in delivery.exports)))
    out.append((SECRETS_DIR, _tar(SECRETS_DIR, [*entries, (f"{SECRETS_DIR}/{READY}", "")], 0o500, uid, gid)))
    return out
