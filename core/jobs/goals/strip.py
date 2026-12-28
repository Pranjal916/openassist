"""What `GET /today/strip` says and what the owner does to a goal or an idea.

No progress is drawn for a goal: nothing yet records a plan step as done, so a bar would be a guess."""

from __future__ import annotations

from typing import Any

from core.jobs.goals.store import Goal, IdeaRow, SqliteGoals, SqliteIdeas

__all__ = ["goal_row", "idea_row", "strip"]

#: The most cards the strip draws: goals first, then ideas.
MAX_CARDS = 8


def goal_row(goal: Goal) -> dict[str, Any]:
    return {"kind": "goal", "id": goal.id, "title": goal.title, "chats": goal.chats, "worked_ms": goal.worked_ms,
            "href": f"/chat/{goal.session_id}" if goal.session_id else "/chat"}


def idea_row(idea: IdeaRow) -> dict[str, Any]:
    return {"kind": "idea", "id": idea.id, "title": idea.title, "why": idea.why, "href": idea.href, "made_ms": idea.made_ms}


def strip(goals: SqliteGoals, ideas: SqliteIdeas) -> list[dict[str, Any]]:
    """The cards: the open goals, the most recently worked first, then the open ideas, newest first."""
    return ([goal_row(g) for g in goals.open()] + [idea_row(i) for i in ideas.open()])[:MAX_CARDS]
