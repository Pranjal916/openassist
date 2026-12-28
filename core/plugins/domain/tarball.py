"""An Agent Plugin package's tarball, from the owner's pin to the files an install parses.

The source is `package:<https URL>#sha256=<64 hex>`; the URL is one the broker's fetch room can reach, and
the hash is the only thing the bytes are trusted by.

Unpacking is closed: bytes must match the pin first; gzip inflates only to a ceiling, with nothing after;
entries are regular files or directories only (no links, devices, duplicates, absolute or dot paths);
count and sizes are capped; gaps between entries, sparse files and long extended-header chains refuse.
Nothing touches disk. One wrapping folder holding `plugin.json`, or a root `.`, is stripped.

`unpack` raises only `PackageRefused`; any other reader failure is `_UNREADABLE`, since `tarfile` errors can
carry archive bytes. An unpack takes seconds at most; keep it off page-serving threads.
"""

from __future__ import annotations

import io
import re
import struct
import tarfile
import zlib
from collections.abc import Mapping
from dataclasses import dataclass

from core.workload import egress
from core.workload.fetch import MAX_BYTES, MAX_URL, URL, host_of
from core.util.fingerprint import sha256_hex

__all__ = ["MAX_CHAIN", "MAX_ENTRIES", "MAX_FILE", "MAX_SOURCE", "MAX_UNPACKED", "PackageRefused", "Pin", "pack", "pin", "unpack"]

MAX_UNPACKED = 4 * 1024 * 1024
MAX_FILE = 1024 * 1024
#: Headers read, directories included: a tar of empty entries is 512 bytes each.
MAX_ENTRIES = 2048
_SOURCE = re.compile(rf"package:({URL})#sha256=([0-9a-f]{{64}})")
#: `package:` + the longest URL + `#sha256=` + 64 digits.
MAX_SOURCE = len("package:") + MAX_URL + len("#sha256=") + 64
#: Extended headers (`x`, `g`, `L`, `K`) in a row: a real archive has two or three, and `tarfile` reads each by calling itself.
MAX_CHAIN = 8
_BLOCK = 512
_EXTENDED = (b"x", b"g", b"L", b"K")
_MANIFEST = "plugin.json"
#: Every other reader failure's sentence: `tarfile` errors can carry archive bytes.
_UNREADABLE = "the package is not a tar archive this parser reads"


class PackageRefused(ValueError):  # noqa: N818
    """An archive broke a rule. The sentence names the rule and never a name or byte of the archive; `unpack` raises nothing else."""


@dataclass(frozen=True)
class Pin:
    """What the owner named: the URL the tarball is read at and the sha256 it must have."""

    url: str
    sha256: str


def pin(source: str) -> Pin:
    """`package:<url>#sha256=<hex>` as a `Pin`, else `PackageRefused` (another scheme, an unlistable host, a query, a bad hash)."""
    found = _SOURCE.fullmatch(source) if len(source) <= MAX_SOURCE else None
    if found is None:
        raise PackageRefused("a package is named as package:https://<host>/<path>#sha256=<64 hex digits>, with no port, query or userinfo")
    if refused := egress.problem(host_of(found[1])):
        raise PackageRefused(refused[1])
    return Pin(found[1], found[2])


def _inflate(data: bytes) -> bytes:
    if data[:2] != b"\x1f\x8b":
        raise PackageRefused("the package is not a gzip tarball")
    stream = zlib.decompressobj(zlib.MAX_WBITS | 16)
    try:
        raw = stream.decompress(data, MAX_UNPACKED + 1)
        if len(raw) > MAX_UNPACKED or stream.unconsumed_tail:
            raise PackageRefused(f"the package unpacks to more than {MAX_UNPACKED} bytes")
        if stream.unused_data or not stream.eof:
            raise PackageRefused("the package's gzip stream is cut short or has bytes after its end")
    except zlib.error:
        raise PackageRefused("the package's gzip stream is damaged") from None
    return raw


def _size(block: bytes) -> int | None:
    """A header's size if plain octal, else `None` (left to `tarfile`); never negative, so walks always advance."""
    field = block[124:136].split(b"\0")[0].strip()
    return int(field or b"0", 8) if re.fullmatch(rb"[0-7]{0,11}", field) else None


def _chained(raw: bytes) -> None:
    """Refuse more than `MAX_CHAIN` extended headers in a row (`tarfile` recurses, and would hit `RecursionError`).

    An unreadable size ends the walk; `tarfile` then refuses through the catch-all."""
    run = offset = 0
    while offset + _BLOCK <= len(raw) and raw[offset:offset + _BLOCK].strip(b"\0"):
        block = raw[offset:offset + _BLOCK]
        run = run + 1 if block[156:157] in _EXTENDED else 0
        if run > MAX_CHAIN:
            raise PackageRefused(f"the package chains more than {MAX_CHAIN} extended headers in a row")
        if (size := _size(block)) is None:
            return
        offset += _BLOCK + -(-size // _BLOCK) * _BLOCK


def _past_global(raw: bytes, offset: int) -> int:
    """`offset` past any global pax headers there; `tarfile` does not step back over a `g`, as in `git archive` output."""
    for _ in range(MAX_CHAIN):
        block = raw[offset:offset + _BLOCK]
        if len(block) < _BLOCK or block[156:157] != b"g" or (size := _size(block)) is None:
            break
        offset += _BLOCK + -(-size // _BLOCK) * _BLOCK
    return offset


def _name(raw: str) -> str:
    """An entry's path in the package: no `./` in front, and nothing a path cannot be (absolute, a backslash, a dot segment)."""
    name = raw.removeprefix("./")
    if not name or name.startswith("/") or "\\" in name or any(part in ("", ".", "..") for part in name.rstrip("/").split("/")):
        raise PackageRefused("the package holds a path that is absolute, has a backslash or a dot segment, or is empty")
    return name


def _unwrapped(files: dict[str, bytes]) -> dict[str, bytes]:
    """`files` without the one folder that holds every entry, when there is one and `plugin.json` is in it: a lone `skills/` is not a wrapper."""
    tops = {path.partition("/")[0] for path in files}
    if len(tops) != 1 or any("/" not in path for path in files) or f"{next(iter(tops))}/{_MANIFEST}" not in files:
        return files
    (top,) = tops
    return {path.removeprefix(top + "/"): body for path, body in files.items()}


def _take(tar: tarfile.TarFile, member: tarfile.TarInfo, files: dict[str, bytes]) -> None:
    """Add a file the ceilings allow; a folder or root `.` holds nothing; any other kind, sparse included, refuses."""
    if member.isdir() and member.name.rstrip("/") in ("", "."):
        return
    name = _name(member.name)
    if member.isdir():
        return
    if not member.isreg() or member.issparse():
        raise PackageRefused("the package holds a link, a device, a sparse file or another entry that is not a file or a folder")
    body = tar.extractfile(member)
    if name in files or body is None or not 0 <= member.size <= MAX_FILE:
        raise PackageRefused("the package names a file twice, or holds one over the ceiling")
    if sum(map(len, files.values())) + member.size > MAX_UNPACKED:
        raise PackageRefused(f"the package unpacks to more than {MAX_UNPACKED} bytes")
    files[name] = body.read()


def unpack(data: bytes, sha256: str) -> dict[str, bytes]:
    """The tarball's files if it hashes to `sha256` and holds only files and folders; else `PackageRefused`, never naming
    archive content."""
    if len(data) > MAX_BYTES:
        raise PackageRefused(f"the package is over {MAX_BYTES} bytes")
    if sha256_hex(data) != sha256:
        raise PackageRefused("the package is not the one the sha256 names")
    files: dict[str, bytes] = {}
    raw = _inflate(data)
    _chained(raw)
    try:
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as tar:
            expected = 0
            for count, member in enumerate(tar, start=1):
                if count > MAX_ENTRIES:
                    raise PackageRefused(f"the package holds more than {MAX_ENTRIES} entries")
                expected = _past_global(raw, expected)
                if member.offset != expected:        # `tarfile` passed over a header it could not use (a pax `size` of -1) between two entries
                    raise PackageRefused("the package has bytes between two entries that no entry holds")
                _take(tar, member, files)
                expected = tar.offset
            expected = _past_global(raw, expected)
            if tar.offset != expected or raw[expected:].strip(b"\0"):       # ... or after the last, where only the zero blocks that end a tar belong
                raise PackageRefused("the package has bytes after its last entry that no entry holds")
    except PackageRefused:
        raise
    except Exception:                                        # noqa: BLE001  tarfile's errors, a bad number, a deep chain: one sentence, none of the archive
        raise PackageRefused(_UNREADABLE) from None
    return _unwrapped(files)


#: A gzip member with no name, no comment and no time (RFC 1952): the magic, deflate, no flags, mtime 0, the best-compression flag, OS unknown.
_GZIP_HEADER = b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x02\xff"


def pack(files: Mapping[str, bytes]) -> bytes:
    """`files` as a reproducible gzip tarball `unpack` reads back: sorted, files only, 0644, uid/gid 0 unnamed, mtime 0,
    PAX only where needed, gzip with no name or time at level 9. Nothing is checked."""
    raw = io.BytesIO()
    with tarfile.open(fileobj=raw, mode="w", format=tarfile.PAX_FORMAT) as tar:
        for path in sorted(files):
            info = tarfile.TarInfo(path)
            info.size, info.mode, info.mtime, info.uid, info.gid, info.uname, info.gname = len(files[path]), 0o644, 0, 0, 0, "", ""
            tar.addfile(info, io.BytesIO(files[path]))
    body = raw.getvalue()
    deflate = zlib.compressobj(9, zlib.DEFLATED, -zlib.MAX_WBITS, 8, zlib.Z_DEFAULT_STRATEGY)
    return _GZIP_HEADER + deflate.compress(body) + deflate.flush() + struct.pack("<II", zlib.crc32(body), len(body) & 0xFFFFFFFF)
