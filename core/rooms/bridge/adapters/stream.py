"""A room's stream as the transport the SDK's `ClientSession` runs on, as `mcp.client.stdio` is for a subprocess.

The socket is the engine's attach connection for the room's container: frames in, the server's stdin out. Two tasks bridge it
to the session's memory streams, with no buffer between them, so nothing is read ahead of a message the session has taken. The
reader hands a line to the parser only after `Lines` has returned it whole and inside the allowance. Nothing the server
wrote is logged or kept in an error: a line that is not JSON-RPC reaches the session as a bare `ValueError`.
"""

from __future__ import annotations

import asyncio
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import anyio
from anyio.streams.memory import MemoryObjectReceiveStream, MemoryObjectSendStream
from mcp.client._transport import TransportStreams
from mcp.shared.message import SessionMessage
from mcp_types import jsonrpc_message_adapter

from core.rooms.bridge.domain.frames import Flood, Lines, Torn

__all__ = ["SocketWire", "open_wire", "parse_line"]

READ_CHUNK = 65536


def parse_line(line: bytes) -> SessionMessage | Exception:
    try:
        return SessionMessage(jsonrpc_message_adapter.validate_json(line, by_name=False))
    except ValueError:
        return ValueError("a line that is not a JSON-RPC message")


class SocketWire:
    def __init__(self, cap: int, writer: asyncio.StreamWriter) -> None:
        self.cut: str | None = None
        self._lines = Lines(cap)
        self._writer = writer
        self._inbound_send, inbound = anyio.create_memory_object_stream[SessionMessage | Exception](0)
        outbound, self._outbound_recv = anyio.create_memory_object_stream[SessionMessage](0)
        self._streams: TransportStreams = (inbound, outbound)

    def streams(self) -> TransportStreams:
        return self._streams

    def renew(self, cap: int, line_cap: int | None = None) -> None:
        self._lines.renew(cap, line_cap)

    def let_go(self) -> None:
        """Close the stream now, whatever is unsent. The engine closes the container's stdin and nothing more: a server that
        ignores end of file keeps running, so whoever holds the room stops it when the session ends."""
        self._writer.transport.abort()

    async def read_from(self, reader: asyncio.StreamReader) -> None:
        send: MemoryObjectSendStream[SessionMessage | Exception] = self._inbound_send
        async with send:
            try:
                while chunk := await reader.read(READ_CHUNK):
                    for line in self._lines.feed(chunk):
                        await send.send(parse_line(line))
                self.cut = "closed"
            except Flood:
                self.cut = "flood"
            except Torn:
                self.cut = "protocol"
            except MemoryError:
                self.cut = "memory"
            except (OSError, anyio.BrokenResourceError, anyio.ClosedResourceError):
                self.cut = self.cut or "closed"
            if self.cut:
                self.let_go()

    async def write_to(self) -> None:
        receive: MemoryObjectReceiveStream[SessionMessage] = self._outbound_recv
        try:
            async with receive:
                async for message in receive:
                    self._writer.write(message.message.model_dump_json(by_alias=True, exclude_unset=True).encode() + b"\n")
                    await self._writer.drain()
        except OSError:
            self.cut = self.cut or "closed"
            self.let_go()


@asynccontextmanager
async def open_wire(sock: socket.socket, cap: int) -> AsyncIterator[SocketWire]:
    reader, writer = await asyncio.open_connection(sock=sock)
    wire = SocketWire(cap, writer)
    async with anyio.create_task_group() as tasks:
        tasks.start_soon(wire.read_from, reader)
        tasks.start_soon(wire.write_to)
        try:
            yield wire
        finally:
            wire.let_go()
            tasks.cancel_scope.cancel()
