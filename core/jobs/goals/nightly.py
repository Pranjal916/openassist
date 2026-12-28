"""The nightly ideas: a few suggestions for the strip, only when the owner's Proactivity allows them (Balanced and Proactive, never Quiet). Old
ones come off first, so the strip turns over; the model is asked only for the room that is left, and an empty answer is a good one."""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

from core.jobs.goals.ideas import MAX_IDEAS, Idea, Place
from core.jobs.goals.store import SqliteIdeas

__all__ = ["Asker", "Filed", "SHELF_MS", "run"]

#: How long an idea stays on the strip if nobody taps or dismisses it.
SHELF_MS = 3 * 86_400_000


class Asker(Protocol):
    """The model behind the ideas: `core/jobs/ideas.py`'s `ModelAsker`, so this package reaches no model or meter itself."""

    def ask(self, places: Sequence[Place], recent: Sequence[str], open_titles: Sequence[str]) -> tuple[tuple[Idea, ...], str]:
        """`(ideas, "")`, or `((), why)` when the model could not be asked or its answer was no use."""


@dataclass(frozen=True)
class Filed:
    """How a night went: how many ideas were filed, and `why` when it could not be (empty when it did or had nothing to do)."""

    filed: int
    why: str = ""
    said: str = ""

    def summary(self) -> str:
        return self.why or self.said or f"filed {self.filed} idea{'s' if self.filed != 1 else ''}"


def run(ideas: SqliteIdeas, asker: Asker | None, *, dial: str, places: Sequence[Place], recent: Sequence[str], now_ms: int, why_not: str = "") -> Filed:
    """File tonight's ideas. `dial` is the Proactivity lever; `asker` is None when the job class has no model, and `why_not` says so."""
    if dial not in ("balanced", "proactive"):
        return Filed(0, said="Proactivity is Quiet, so no ideas were looked for")
    ideas.expire(now_ms - SHELF_MS)
    room = MAX_IDEAS - len(ideas.open())
    if room <= 0 or not recent:
        return Filed(0, said="the strip is full" if room <= 0 else "no conversation to look at yet")
    if asker is None:
        return Filed(0, why_not or "no ideas: there is no model to ask")
    found, why = asker.ask(places, recent, [i.title for i in ideas.open()])
    return Filed(ideas.add(found[:room]), why)
