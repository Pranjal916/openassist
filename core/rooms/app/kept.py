"""Rooms kept for their chats (`RoomSpec.keep`, docs/specs/browser.md): which room a chat's start joins, and how many are kept.

A kept room is joined only when it is the room the start would make and no call is in flight (`same`); the broker stops it
otherwise. A resumed step names the room it was approved in, and a start that cannot join that one starts nothing.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import secrets
from collections.abc import Mapping
from typing import Any

from core.rooms.domain.record import RoomRecord
from core.rooms.ports import Handover
from core.workload import spec

__all__ = ["KEPT_CHATS", "KEPT_ROOMS", "SESSION_ENDED", "Kept", "handed", "idlest", "same"]

#: Rooms kept for their chats at once (each holds a bridge slot and its memory); a start past it stops the idlest first.
KEPT_ROOMS = 2
#: Chats whose latest kept room is remembered, to say "a new session" when it closed; the least recently started go first.
KEPT_CHATS = 256
#: Why a resumed step's kept room cannot be joined: it closed, or is not the one the step was approved in.
SESSION_ENDED = "the session this step was approved for has closed"
#: This process's key for `handed`, so the digest held of a short secret is no offline check of a guess at it.
_KEY = secrets.token_bytes(32)


class Kept:
    """The latest room kept for each (plugin, chat), live or not. `live` is the broker's: each entry has `chat`, `last` and `lock`."""

    def __init__(self) -> None:
        self._latest: dict[tuple[str, str], str] = {}

    def of(self, plugin: str, chat: str, expect: str, live: Mapping[str, Any]) -> str | None:
        """The live room kept for `chat`; `session_ended` when it is not `expect`."""
        room = self._latest.get((plugin, chat)) if chat else None
        room = room if room in live else None
        if expect and expect != room:
            raise spec.Refused("session_ended", SESSION_ENDED)
        return room

    def started(self, plugin: str, chat: str, room: str) -> bool:
        """Note `room` as the chat's; whether an earlier one had been kept for it (and so closed)."""
        renewed = self._latest.pop((plugin, chat), None) is not None
        self._latest[(plugin, chat)] = room
        if len(self._latest) > KEPT_CHATS:
            del self._latest[next(iter(self._latest))]
        return renewed


def idlest(live: Mapping[str, Any]) -> list[str]:
    """The kept rooms to stop, idlest first and never one with a call in flight, so that another may be kept."""
    over = sum(1 for entry in live.values() if entry.chat) - KEPT_ROOMS + 1
    return [room for _, room in sorted((entry.last, room) for room, entry in live.items() if entry.chat and not entry.lock.locked())][:max(0, over)]


def handed(values: Mapping[str, str]) -> str:
    """The exact secret values a room was handed, by name, as one keyed digest: a short or empty value (an optional password set, changed or
    cleared) counts, where the strike list (`answer.needles`) drops it."""
    return hmac.new(_KEY, json.dumps(sorted(values.items())).encode(), hashlib.sha256).hexdigest()


def same(entry: Any, record: RoomRecord | None, at: tuple[str, str, tuple[str, ...]], handover: Handover) -> bool:
    """Whether a kept room is the one a start would make: its (digest, image, folders) `at`, the tools and the exact secret values, and idle."""
    return (entry is not None and record is not None and not entry.lock.locked() and (record.digest, record.image, record.mounts) == at
            and entry.offered == handover.tools and entry.handed == handed(handover.secrets))
