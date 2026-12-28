"""What the broker keeps of a room it opened a session for, for the room's life."""

from __future__ import annotations

import threading
from dataclasses import dataclass

from core.rooms.ports import BridgeRoom

__all__ = ["Live"]


@dataclass
class Live:
    """A room's session, the key its image is held under, the tools it offered and the values it was handed."""

    session: BridgeRoom
    #: The key the room's image is held under (`image.reference`), which a plugin's pin records as its closure.
    closure: str
    offered: tuple[str, ...]
    #: The values the room was handed, to strike from its answers.
    struck: tuple[str, ...]
    #: A session carries one request at a time.
    lock: threading.Lock
    last: float
    summary: str = ""      # what the server said it is for, as one clean line (`describe.summary`)
    #: The chat it is kept for (`RoomSpec.keep`, "" for one turn), whether that chat's earlier kept room had closed, and the keyed hash of the exact secret values it was handed (`kept.handed`), which a join compares.
    chat: str = ""
    renewed: bool = False
    handed: str = ""
