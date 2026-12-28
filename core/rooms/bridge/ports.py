"""What a session needs of the stream it runs on, so that the use case names no socket."""

from __future__ import annotations

from typing import Protocol

from mcp.client._transport import TransportStreams

__all__ = ["Wire"]


class Wire(Protocol):
    #: Why the stream ended, once it has (`flood`, `closed`, `protocol`); `None` while it is open.
    cut: str | None

    def streams(self) -> TransportStreams:
        """The SDK's read and write ends: parsed messages in, messages out."""
        ...

    def renew(self, cap: int, line_cap: int | None = None) -> None:
        """A new operation begins: the bytes it may read are `cap`, and no line of it may be longer than `line_cap`."""
        ...
