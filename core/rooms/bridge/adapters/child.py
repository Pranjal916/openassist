"""One room's process. It takes the broker's connection, receives the room's stream as a descriptor on it, runs the session,
answers the broker's requests about it and exits when the session ends, the broker hangs up or the room's server cannot be
spoken to. Nothing a server wrote leaves this process except in the answer to the request that asked for it, and the only
line it logs is why the session ended.
"""

from __future__ import annotations

import asyncio
import contextlib
import os
import resource
import signal
import socket
import sys
from collections.abc import Awaitable
from typing import TypeVar

import anyio

from core.rooms.bridge.adapters.stream import open_wire
from core.rooms.bridge.app.session import Declined, Ended, RoomSession
from core.rooms.bridge.domain import protocol
from core.rooms.bridge.domain.protocol import BadRequest, Request

__all__ = ["run"]

T = TypeVar("T")

#: The first request must arrive with its descriptor in this long.
FIRST_LINE_WITHIN_S = 10.0
MAX_FDS = 4


def _first_request(conn: socket.socket) -> tuple[Request, socket.socket] | None:
    """The opening request and the room's stream; None after a ping or a refusal. The first line is read whole, because a byte
    left unread turns the close into a reset that eats the answer, and every descriptor that came with it is closed unless used."""
    conn.settimeout(FIRST_LINE_WITHIN_S)
    data, fds = b"", []
    try:
        while b"\n" not in data and len(data) <= protocol.MAX_REQUEST_BYTES:
            more, got, _flags, _addr = socket.recv_fds(conn, 65536, MAX_FDS)
            fds += got
            if not more:
                break
            data += more
        line, _, rest = data.partition(b"\n")
        request = protocol.parse_request(line)
        if rest or len(fds) != {"open": 1, "ping": 0}.get(request.op):
            raise BadRequest("a ping, or an open with one descriptor, alone, comes first")
        if request.op == "open":
            return request, socket.socket(fileno=fds[0])
        reply = protocol.ok()
    except (BadRequest, OSError) as exc:
        reply = protocol.failure("bad_request", str(exc))
    for fd in fds:
        os.close(fd)
    with contextlib.suppress(OSError):
        conn.sendall(reply)
    return None


async def _reply(writer: asyncio.StreamWriter, reply: bytes) -> None:
    """A broker that has gone is found by the next read, which ends the session."""
    writer.write(reply)
    with contextlib.suppress(ConnectionError):
        await writer.drain()


async def _unless_hung_up(reader: asyncio.StreamReader, work: Awaitable[T]) -> T | None:
    """`work`'s result, or None if the broker hangs up first: it sends nothing while a call is in flight, so a byte or the end of
    the stream both mean it is done with this room. A call nobody waits for is dropped, and the room's slot is free at once."""
    call, gone = asyncio.ensure_future(work), asyncio.ensure_future(reader.read(1))
    try:
        await asyncio.wait({call, gone}, return_when=asyncio.FIRST_COMPLETED)
        return call.result() if call.done() else None
    finally:
        call.cancel()
        gone.cancel()
        await asyncio.gather(call, gone, return_exceptions=True)


async def _requests(reader: asyncio.StreamReader, writer: asyncio.StreamWriter, session: RoomSession, room: str) -> int:
    """Answer requests until the broker closes, hangs up or the session ends. The exit code is 0 unless it ended."""
    while True:
        try:
            line = await reader.readuntil(b"\n")
        except asyncio.LimitOverrunError:
            await _reply(writer, protocol.failure("bad_request", "the request is longer than the bridge reads"))
            return _ended(room, "bad_request")                                   # the reader is no longer at a line
        except (asyncio.IncompleteReadError, ConnectionError):
            return 0
        try:
            request = protocol.parse_request(line)
        except BadRequest as exc:
            await _reply(writer, protocol.failure("bad_request", str(exc)))
            continue
        if request.op != "call":
            await _reply(writer, protocol.failure("bad_request", "the session is already open"))
            continue
        try:
            result = await _unless_hung_up(reader, session.call(request.tool, request.arguments, deadline_s=request.deadline_s,
                                                                max_bytes=request.max_bytes))
        except Declined as exc:
            await _reply(writer, protocol.failure("server_error", str(exc)))
        except Ended as exc:
            await _reply(writer, protocol.failure(exc.code, exc.detail))
            return _ended(room, exc.code)
        else:
            if result is None:
                return 0
            await _reply(writer, protocol.ok(result=result))


def _ended(room: str, code: str) -> int:
    print(f"  bridge  room {room}: session ended: {code}", file=sys.stderr, flush=True)
    return 1


async def _serve(conn: socket.socket, stream: socket.socket, opening: Request) -> int:
    reader, writer = await asyncio.open_connection(sock=conn, limit=protocol.MAX_REQUEST_BYTES)
    async with open_wire(stream, opening.max_bytes) as wire, RoomSession(wire) as session:
        try:
            opened = await session.open(deadline_s=opening.deadline_s, max_bytes=opening.max_bytes)
        except (Ended, Declined) as exc:
            code, detail = (exc.code, exc.detail) if isinstance(exc, Ended) else ("protocol", str(exc))
            await _reply(writer, protocol.failure(code, detail))
            return _ended(opening.room, code)
        await _reply(writer, protocol.ok(tools=opened.tools, pin=opened.pin, instructions=opened.instructions))
        return await _requests(reader, writer, session, opening.room)


def limit_memory(extra: int) -> None:
    """Linux: this process may add `extra` bytes of private memory to the memory it was forked with, and past that an allocation
    fails (`MemoryError`, which ends the session as `memory`). Elsewhere there is no way to say it, and none is said."""
    try:
        with open("/proc/self/status", encoding="ascii") as status:
            held = next(int(line.split()[1]) << 10 for line in status if line.startswith("VmData:"))
        resource.setrlimit(resource.RLIMIT_DATA, (held + extra, held + extra))
    except (OSError, StopIteration, ValueError):
        return


def run(conn: socket.socket, memory_bytes: int = protocol.CHILD_MEMORY_BYTES) -> int:
    """Serve one connection to its end; the exit code of the process."""
    signal.signal(signal.SIGTERM, signal.SIG_DFL)
    limit_memory(memory_bytes)
    first = _first_request(conn)
    if first is None:
        return 0
    opening, stream = first
    conn.settimeout(None)
    return anyio.run(_serve, conn, stream, opening, backend="asyncio")
