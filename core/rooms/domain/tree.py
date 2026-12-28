"""The closure's tree hash, taken over the tar the engine streams for a directory of an image, so nothing in the image runs.

The definition is the closure vector's (`tests/fixtures/mcp/closure-vector`): sha256 over the entries sorted by the bytes of
their names, each as `<kind> TAB <mode> TAB <size> TAB <content sha256 or "-"> TAB <length of the name in bytes> TAB <name> LF`,
where kind is f or d, mode is 0755 for a directory and for a file with any execute bit and 0644 otherwise, and the name is
relative to the root without a trailing slash. Owner, time and the other mode bits are not part of it. A top-level
`lost+found` is not part of the closure; a link, device or fifo has no hash, so the closure is plain files and directories.
"""

from __future__ import annotations

import hashlib
import io
import tarfile
from collections.abc import Iterable

from core.workload.spec import Refused
from core.util.fingerprint import sha256_hex

__all__ = ["tree_sha256"]

_CHUNK = 1 << 20


class _Stream(io.RawIOBase):
    """A file-like over an iterator of chunks, so `tarfile` reads the engine's stream as it arrives and holds none of it."""

    def __init__(self, chunks: Iterable[bytes]) -> None:
        self._chunks, self._rest = iter(chunks), b""

    def readable(self) -> bool:
        return True

    def readinto(self, buffer: memoryview) -> int:  # type: ignore[override]
        while not self._rest:
            self._rest = next(self._chunks, b"")
            if not self._rest:
                return 0
        taken, self._rest = self._rest[:len(buffer)], self._rest[len(buffer):]
        buffer[:len(taken)] = taken
        return len(taken)


def _relative(name: str, root: str) -> str:
    path = name.rstrip("/")
    if root:
        if path != root and not path.startswith(root + "/"):
            raise Refused("closure_not_plain", "the archive holds an entry outside the closure's directory")
        path = path[len(root):].lstrip("/")
    if path.startswith("/") or ".." in path.split("/"):
        raise Refused("closure_not_plain", "the archive holds an entry whose name leaves the closure")
    return path


def tree_sha256(chunks: Iterable[bytes], root: str = "") -> str:
    """The hash of the tar in `chunks`; `root` is the top directory the engine names the entries under (`mcp` for `/mcp`)."""
    records: list[tuple[bytes, str]] = []
    with tarfile.open(fileobj=io.BufferedReader(_Stream(chunks)), mode="r|") as tar:
        for member in tar:
            name = _relative(member.name, root)
            if name in ("", "lost+found") or name.startswith("lost+found/"):
                continue
            raw = name.encode("utf-8", "surrogateescape")
            if member.isdir():
                records.append((raw, f"d\t0755\t0\t-\t{len(raw)}\t{name}\n"))
            elif member.isreg() and (body := tar.extractfile(member)) is not None:
                digest = hashlib.sha256()
                while chunk := body.read(_CHUNK):
                    digest.update(chunk)
                mode = 0o755 if member.mode & 0o111 else 0o644
                records.append((raw, f"f\t{mode:04o}\t{member.size}\t{digest.hexdigest()}\t{len(raw)}\t{name}\n"))
            else:
                raise Refused("closure_not_plain", "the closure holds a link, device or fifo; it holds files and directories only")
    body_text = "".join(line for _, line in sorted(records, key=lambda r: r[0]))
    return sha256_hex(body_text, "surrogateescape")
