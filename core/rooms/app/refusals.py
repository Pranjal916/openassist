"""Why a plugin's last start was refused, kept in the broker's own audit file for the console to read.

**ONLY A REFUSAL THE PLUGIN'S OWN STATE EXPLAINS IS KEPT.** The agent can post a start under any installed plugin's name that passes
admission, with a digest or a ticket the sentinel never minted. A refusal that comes from the request (`Policy.check`, `admit`, the digest
the room is not on, hostd's no, which the broker cannot tell from a plugin hostd would not serve) says nothing about the plugin, and would
replace the one the owner needs to read; it is never written. Two stretches of a start are kept (`Broker.start` wraps them in `noting`): the
folders, since the mount rules and the look at the host judge the owner's settings and the machine whoever asks, and everything after hostd
handed the room over, when the ticket was the sentinel's and spent. A start of the plugin's own room that succeeds clears it. An install
room is joined no folder, so it neither writes nor clears one.

**A WRITE THAT FAILS CHANGES NO START'S ANSWER.** The record is a convenience beside the start: after a good start the room is running
with its session open, and a refusal is answered with the policy's own code, so a journal that cannot be written is one line in the log.
"""

from __future__ import annotations

import contextlib
import logging
from collections.abc import Callable, Iterator
from typing import TYPE_CHECKING

from core.workload.spec import Refused
from core.rooms.domain.record import Refusal

if TYPE_CHECKING:
    from core.rooms.adapters.journal import SqliteJournal

__all__ = ["SENTENCE_MAX", "Refusals"]

logger = logging.getLogger(__name__)

#: The most of a sentence that is kept: a folder may be 4096 characters, and the page it is shown on is a line of prose.
SENTENCE_MAX = 1000


def _cut(sentence: str) -> str:
    return sentence if len(sentence) <= SENTENCE_MAX else sentence[:SENTENCE_MAX - 1] + "…"


class Refusals:
    def __init__(self, journal: SqliteJournal, clock: Callable[[], float]) -> None:
        self._journal, self._clock = journal, clock

    def last(self, plugin: str) -> Refusal | None:
        return self._journal.refusal(plugin)

    @contextlib.contextmanager
    def noting(self, plugin: str, *, own: bool) -> Iterator[None]:
        """Around a stretch of a start whose refusals are the plugin's: a `Refused` raised inside is kept for `plugin` and raised again, as it
        was. `own` is False for an install room."""
        try:
            yield
        except Refused as exc:
            if own:
                kept = Refusal(plugin, self._clock(), exc.code, _cut(str(exc)))
                self._best_effort(plugin, lambda: self._journal.refused(kept))
            raise

    def cleared(self, plugin: str, *, own: bool) -> None:
        """A start of the plugin's own room succeeded. Failures of the engine or the bridge are neither a refusal nor a success and never get here."""
        if own:
            self._best_effort(plugin, lambda: self._journal.cleared(plugin))

    @staticmethod
    def _best_effort(plugin: str, write: Callable[[], None]) -> None:
        try:
            write()
        except Exception:                                                        # noqa: BLE001
            logger.warning("rooms: the audit file would not take the refusal record of %s", plugin, exc_info=True)
