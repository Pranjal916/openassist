"""The engine's attach stream, turned into the lines a server wrote, within a byte allowance. Pure: bytes in, lines out."""

from __future__ import annotations

import pytest

from core.rooms.bridge.domain.frames import Flood, Lines, Torn
from tests.bridge.conftest import STDERR, STDOUT, frame


def test_stdout_frames_become_lines_wherever_the_chunks_break():
    wire = frame(STDOUT, b'{"a":1}\n{"b"') + frame(STDOUT, b':2}\n\n{"c":3}\n')
    for size in (1, 3, 8, 9, len(wire)):
        lines = Lines(1000)
        got = [line for i in range(0, len(wire), size) for line in lines.feed(wire[i:i + size])]
        assert got == [b'{"a":1}', b'{"b":2}', b'{"c":3}'], size


def test_stderr_is_not_a_line_but_it_is_read_and_so_counts():
    lines = Lines(200)
    assert lines.feed(frame(STDERR, b"warning: x\n")) == []
    assert lines.feed(frame(STDOUT, b"ok\n")) == [b"ok"]
    with pytest.raises(Flood):
        Lines(20).feed(frame(STDERR, b"x" * 20))


def test_the_allowance_is_every_byte_read_headers_included_and_it_is_cut_when_passed():
    lines = Lines(8 + 5)
    assert lines.feed(frame(STDOUT, b"1234\n")) == [b"1234"]
    with pytest.raises(Flood):
        lines.feed(b"\x01")
    with pytest.raises(Flood):
        Lines(8 + 5).feed(frame(STDOUT, b"12345\n"))


def test_a_line_longer_than_the_allowance_is_never_returned():
    lines = Lines(100)
    got: list[bytes] = []
    with pytest.raises(Flood):
        for _ in range(100):
            got += lines.feed(frame(STDOUT, b"x" * 10))
    assert got == []


def test_a_new_operation_gets_a_new_allowance_and_a_partial_line_carries_over():
    lines = Lines(30)
    assert lines.feed(frame(STDOUT, b"ab")) == []
    lines.renew(30)
    assert lines.feed(frame(STDOUT, b"cd\n")) == [b"abcd"]
    lines.renew(30)
    assert lines.feed(frame(STDOUT, b"x\n")) == [b"x"]


@pytest.mark.parametrize("header", [b"\x00\x00\x00\x00\x00\x00\x00\x01", b"\x03\x00\x00\x00\x00\x00\x00\x01",
                                    b"\x01\x01\x00\x00\x00\x00\x00\x01", b"\x01\x00\x00\x01\x00\x00\x00\x01"])
def test_a_header_the_engine_would_not_write_is_a_torn_stream(header):
    with pytest.raises(Torn):
        Lines(1000).feed(header + b"x")
