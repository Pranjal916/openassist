"""A room's stdout as lines, from the engine's attach stream, within a byte allowance.

The engine frames what a container writes when it has no terminal: an eight byte header (stream, three zero bytes, the
payload size, big-endian) and the payload. Stream 1 is the server's stdout, whose lines are JSON-RPC; stream 2 is its stderr,
which is read and dropped. The allowance counts every byte read, headers and stderr included, so a server cannot spend the
bridge's time on what is thrown away, and a line is returned only once it is whole and inside it: nothing a flood carries
past the cap is ever handed to a parser, or held. A line can also be held to a ceiling of its own: one over it is dropped whole
and never returned, because a parser turns a line into many times its size.
"""

from __future__ import annotations

import struct

__all__ = ["Flood", "Lines", "Torn"]

STDOUT, STDERR = 1, 2
_HEADER = struct.Struct(">B3sI")


class Flood(Exception):  # noqa: N818
    """More bytes were read than the allowance for this operation."""


class Torn(Exception):  # noqa: N818
    """A frame header the engine does not write."""


class Lines:
    def __init__(self, cap: int, line_cap: int | None = None) -> None:
        self._cap, self._line_cap, self._used = cap, line_cap, 0
        self._head = bytearray()
        self._kind, self._left = 0, 0
        self._line = bytearray()

    def renew(self, cap: int, line_cap: int | None = None) -> None:
        """A new operation: a new allowance, and a ceiling on one line if it has one. A line half read stays, and its bytes
        count against the new allowance."""
        self._cap, self._line_cap, self._used = cap, line_cap, len(self._line)

    def feed(self, chunk: bytes) -> list[bytes]:
        """The whole lines `chunk` completes. `Flood` if it takes the operation past its allowance, `Torn` if the stream
        is not the engine's."""
        self._used += len(chunk)
        if self._used > self._cap:
            raise Flood
        lines: list[bytes] = []
        pos = 0
        while pos < len(chunk):
            if self._left == 0:
                pos = self._header(chunk, pos)
                continue
            payload = chunk[pos:pos + self._left]
            pos += len(payload)
            self._left -= len(payload)
            if self._kind == STDOUT:
                lines += self._lines(payload)
        return lines

    def _header(self, chunk: bytes, pos: int) -> int:
        taken = chunk[pos:pos + _HEADER.size - len(self._head)]
        self._head += taken
        if len(self._head) == _HEADER.size:
            kind, reserved, size = _HEADER.unpack(bytes(self._head))
            self._head.clear()
            if kind not in (STDOUT, STDERR) or reserved != b"\0\0\0":
                raise Torn
            self._kind, self._left = kind, size
        return pos + len(taken)

    def _lines(self, payload: bytes) -> list[bytes]:
        *whole, rest = payload.split(b"\n")
        done: list[bytes] = []
        if whole:
            whole[0] = bytes(self._line) + whole[0]
            self._line.clear()
            done = [line for line in whole if line and (self._line_cap is None or len(line) <= self._line_cap)]
        self._line += rest
        return done
