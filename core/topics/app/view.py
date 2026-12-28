"""What `GET /topics` and a rename say: the topics as the Chats pane draws them."""

from __future__ import annotations

from typing import Any

from core.topics.ports import NameTakenError, Topic, Topics

__all__ = ["NameTakenError", "rename", "row", "rows"]


def row(topic: Topic) -> dict[str, Any]:
    return {"id": topic.id, "name": topic.name, "named_by": topic.named_by, "count": topic.count, "updated_ms": topic.updated_ms}


def rows(topics: Topics) -> list[dict[str, Any]]:
    """The live topics that hold a conversation, the largest first."""
    return [row(t) for t in topics.live()]


def rename(topics: Topics, topic_id: str, name: str) -> dict[str, Any] | None:
    """The renamed topic, or None when there is none live by that id. `NameTakenError` when the name is another topic's; `ValueError` for no name."""
    found = topics.rename(topic_id, name)
    return row(found) if found else None
