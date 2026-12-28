"""One room's MCP session, on the SDK's `ClientSession` over the room's stream.

Every operation has a deadline and a byte allowance (`Wire.renew`). A flood, deadline, gone server, memory ceiling or
torn frame ends the session (`Ended`), with no retry. A non-JSON-RPC line is dropped, as the SDK's stdio client
does. A server error (`Declined`) or `isError` result does not end it. Between operations the stream is held tighter
(`IDLE_BYTES`, `IDLE_LINE_BYTES` dropped unparsed); during one, its `max_bytes`.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import dataclass
from types import TracebackType
from typing import Any, TypeVar

import anyio
from mcp import ClientSession, Implementation
from mcp.shared.exceptions import MCPError
from mcp.types import PaginatedRequestParams
from mcp_types import CONNECTION_CLOSED

from core.rooms.bridge.ports import Wire
from core.workload.toolspin import pin_of_list

__all__ = ["Declined", "Ended", "Opened", "RoomSession"]

T = TypeVar("T")
#: What a server may send while idle, in all and per line: chatter is tolerated, unasked big lines are not parsed.
IDLE_BYTES = 4 << 20
IDLE_LINE_BYTES = 64 << 10
CLIENT = Implementation(name="openassist-bridge", version="1")


class Ended(Exception):  # noqa: N818
    """The session is over. `code` is `flood`, `deadline`, `closed`, `memory` or `protocol`."""

    def __init__(self, code: str, detail: str = "") -> None:
        super().__init__(code)
        self.code, self.detail = code, detail


class Declined(Exception):  # noqa: N818
    """The server answered the request with a JSON-RPC error. The session is as it was."""


#: What of the server's own `instructions` (its words on what it is for, which `initialize` answers) the bridge passes on: a cut of an untrusted text, which the broker makes one short line of.
INSTRUCTIONS_MAX = 1000


@dataclass(frozen=True)
class Opened:
    tools: list[dict[str, Any]]
    pin: str
    #: What the server said it is for when it initialised, cut at `INSTRUCTIONS_MAX`; empty when it said nothing.
    instructions: str = ""


def as_sent(model: Any) -> dict[str, Any]:
    """An SDK result as sent: protocol field names, only the fields set, so the hashed list is the list that came."""
    return dict(model.model_dump(by_alias=True, mode="json", exclude_unset=True))


class RoomSession:
    def __init__(self, wire: Wire) -> None:
        self._wire = wire
        self._stack = AsyncExitStack()
        self._client: ClientSession

    async def __aenter__(self) -> RoomSession:
        read, write = self._wire.streams()
        self._wire.renew(IDLE_BYTES, IDLE_LINE_BYTES)
        self._client = await self._stack.enter_async_context(ClientSession(read, write, client_info=CLIENT))
        return self

    async def __aexit__(self, kind: type[BaseException] | None, exc: BaseException | None,
                        trace: TracebackType | None) -> None:
        await self._stack.__aexit__(kind, exc, trace)

    async def open(self, *, deadline_s: float, max_bytes: int) -> Opened:
        """`initialize`, then every page of `tools/list`, and the pin over what came."""
        tools, said = await self._run(deadline_s, max_bytes, self._list)
        try:
            return Opened(tools, pin_of_list(tools), said)
        except ValueError:
            raise Ended("protocol", "the server lists a tool twice, or one with no name") from None

    async def call(self, tool: str, arguments: dict[str, Any], *, deadline_s: float, max_bytes: int) -> dict[str, Any]:
        async def work() -> dict[str, Any]:
            return as_sent(await self._client.call_tool(tool, arguments))

        return await self._run(deadline_s, max_bytes, work)

    async def _list(self) -> tuple[list[dict[str, Any]], str]:
        initialised = await self._client.initialize()
        said = initialised.instructions
        tools: list[dict[str, Any]] = []
        cursor = None
        while True:
            page = await self._client.list_tools(params=PaginatedRequestParams(cursor=cursor) if cursor else None)
            tools += [as_sent(tool) for tool in page.tools]
            cursor = page.next_cursor
            if not cursor:
                return tools, said[:INSTRUCTIONS_MAX] if isinstance(said, str) else ""

    async def _run(self, deadline_s: float, max_bytes: int, work: Callable[[], Awaitable[T]]) -> T:
        if self._wire.cut:
            raise Ended(self._wire.cut)
        self._wire.renew(max_bytes)
        try:
            with anyio.fail_after(deadline_s):
                return await work()
        except TimeoutError:
            raise Ended("deadline") from None
        except MemoryError:
            raise Ended("memory") from None
        except MCPError as exc:
            if exc.code != CONNECTION_CLOSED:
                raise Declined(exc.message[:300]) from None
            raise Ended(self._wire.cut or "closed") from None
        except (anyio.ClosedResourceError, anyio.BrokenResourceError, anyio.EndOfStream):
            raise Ended(self._wire.cut or "closed") from None
        except Exception as exc:                                                    # noqa: BLE001
            raise Ended(self._wire.cut or "protocol", type(exc).__name__) from None
        finally:
            self._wire.renew(IDLE_BYTES, IDLE_LINE_BYTES)
