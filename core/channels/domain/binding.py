"""What the owner enrolled on one platform: the ids the owner check (`authority.py`) reads. A shape apart from the check, so an adapter
or the wire may carry it while never reaching the check itself (the import-linter contract in `pyproject.toml`)."""

from __future__ import annotations

from dataclasses import dataclass

__all__ = ["Binding"]


@dataclass(frozen=True)
class Binding:
    """What the owner enrolled: their user id on the platform, the one server (scope) and the channels in it the bot answers in, and
    whether their DM is a way in. `dm_chat` is their 1:1 DM with the bot as the platform named it at connect (`Identity.owner_dm`): once
    pinned, no other chat without a server is their DM, whatever the SDK took it for (a group DM). Empty where the platform names none."""

    platform: str
    owner_id: str
    scope_id: str = ""
    channel_ids: frozenset[str] = frozenset()
    dm: bool = True
    dm_chat: str = ""
