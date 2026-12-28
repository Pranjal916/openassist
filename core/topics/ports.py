"""What topics need from outside: a store for topics and filings, and someone to ask the model."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from core.topics.domain.sorting import Group, Item

__all__ = ["Grouper", "NameTakenError", "Topic", "Topics", "StoreError"]


class StoreError(RuntimeError):
    """The store exists and cannot be read or written. Never an empty list: topics that cannot be read are not 'no topics'."""


class NameTakenError(ValueError):
    """The name is another live topic's. `topic_id` is that topic: a rename onto it is refused."""

    def __init__(self, topic_id: str, name: str) -> None:
        super().__init__(f"another topic is already called {name}")
        self.topic_id = topic_id


@dataclass(frozen=True)
class Topic:
    """A live topic: its name, who last named it (`job` or `owner`), how many conversations it holds and when it last changed."""

    id: str
    name: str
    named_by: str
    count: int
    updated_ms: int


class Topics(Protocol):
    def live(self) -> tuple[Topic, ...]:
        """Every live topic (not merged away) that holds a conversation, the largest first, then the newest."""

    def names(self) -> tuple[str, ...]:
        """The names of every live topic, for the model to prefer: the owner's first."""

    def of(self, session_ids: Sequence[str]) -> dict[str, Topic]:
        """The topic each of these conversations is filed under, by conversation id; one that is in none has no key."""

    def unsorted(self, limit: int) -> tuple[Item, ...]:
        """The conversations worth sorting that are in no topic yet, newest first: spoken in, the owner's, not archived."""

    def file(self, groups: Sequence[Group], *, by: str) -> int:
        """File each group under its topic (made if new; a merged name files into its target); filed ones stay put. Returns how many."""

    def rename(self, topic_id: str, name: str) -> Topic | None:
        """Give a live topic the owner's name for good; None when absent, `NameTakenError` if another has it (ignoring case)."""


class Grouper(Protocol):
    def group(self, items: Sequence[Item], names: Sequence[str]) -> tuple[tuple[Group, ...], str]:
        """`(groups, "")`, or `((), why)` as a sentence; `answered` true after a `why` means the model was reached."""
