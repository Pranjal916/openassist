"""Stopping a plugin's rooms for the owner: Restart on its page, and Off.

A room is the broker's, started for a call and stopped after it, so stopping one is the whole of a restart: the next call starts a new room, which
reads the plugin's files as they are then. It goes through the broker's own stop (`Rooms.stop`), the route the agent may call as well, and so it
never touches a rest (`core/rooms/app/rests.py`): lifting one is the owner's Try now.

A room with a call running is left to finish, as an update leaves it (`accept._restart`), and counted: stopping it would cut a call that may
have half run, and nothing can tell that from one that never did.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.plugins.ports import Rooms, Unavailable

__all__ = ["Stopped", "Unavailable", "stop_idle"]


@dataclass(frozen=True)
class Stopped:
    """How many of the plugin's rooms were stopped, and how many were left because a call was running in them."""

    stopped: int
    busy: int

    def says(self) -> str:
        """What the owner is told, or nothing when no room ran."""
        if self.busy:
            return f"{self.busy} running {'room was' if self.busy == 1 else 'rooms were'} left to finish its call; the next call starts a fresh one."
        return ""


def stop_idle(name: str, rooms: Rooms) -> Stopped:
    """Stop the plugin's rooms that have no call running. `Unavailable` when the broker cannot be asked, or a stop fails; a room already gone is stopped."""
    live = rooms.of(name)
    idle = [room for room in live if not room.busy]
    for room in idle:
        rooms.stop(room.id)
    return Stopped(len(idle), len(live) - len(idle))
