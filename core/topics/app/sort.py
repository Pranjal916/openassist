"""The nightly sorting: the conversations in no topic yet are shown to the model with the names that exist, and what it files is kept.

Only unsorted conversations are asked about, so nothing the owner renamed, merged or filed by hand is ever put to the model again, and a night
with nothing new asks nothing. No model to ask is a refusal with its reason, never a quiet pass.
"""

from __future__ import annotations

from dataclasses import dataclass

from core.topics.domain.sorting import ASK_SIZE, MAX_SORTED
from core.topics.ports import Grouper, Topics

__all__ = ["Sorted", "run"]


@dataclass(frozen=True)
class Sorted:
    """How a night went: how many conversations were filed, `why` when it could not (empty when it did or had nothing to do), and `rest` why the
    batches it passed over were not filed."""

    filed: int
    why: str = ""
    rest: str = ""

    def summary(self) -> str:
        if self.why:
            return self.why
        if not self.filed:
            return "no new conversation to sort"
        return f"filed {self.filed} conversation{'s' if self.filed != 1 else ''} under topics" + (f"; the rest were not: {self.rest}" if self.rest else "")


def run(topics: Topics, grouper: Grouper | None, why_not: str = "") -> Sorted:
    """Sort what is unsorted. `grouper` is None when the job class has no model, and `why_not` says so."""
    items = topics.unsorted(MAX_SORTED)
    if not items:
        return Sorted(0)
    if grouper is None:
        return Sorted(0, why_not or "nothing sorted: there is no model to ask")
    filed, passed = 0, ""
    for start in range(0, len(items), ASK_SIZE):
        # Each batch is filed as it comes. One the model answered with nothing of use is passed over; a model that did not answer is not asked again tonight.
        groups, why = grouper.group(items[start:start + ASK_SIZE], topics.names())
        filed += topics.file(groups, by="job") if groups else 0
        if why and not getattr(grouper, "answered", False):
            return Sorted(filed, why)
        passed = passed or why
    return Sorted(filed, "" if filed else passed, passed)
