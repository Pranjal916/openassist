"""A platform as the host reports it to the console: its owner binding (ids only; the token never leaves the host), what the platform
can do, and whether its client is live, or why it closed. The console re-checks every event it pulls against this binding."""

from __future__ import annotations

from dataclasses import dataclass

from core.channels.domain.binding import Binding
from core.channels.domain.platform import Identity, Limits

__all__ = ["Enrolled"]


@dataclass(frozen=True)
class Enrolled:
    binding: Binding
    limits: Limits
    connected: bool = False
    identity: Identity | None = None
    #: Why the client ended for good after it was ready (`StatusKind.CLOSED`); empty while it is live or never was.
    closed: str = ""

    @property
    def platform(self) -> str:
        return self.binding.platform
