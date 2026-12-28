"""A plugin whose room keeps failing to start rests, and a refused start says until when.

The broker counts, per plugin and in memory only, the starts that failed in a row. After `FAILS_BEFORE_REST` it rests the plugin for `FIRST_REST_S`,
each failed start after that doubling the rest up to `LONGEST_REST_S`; a good start, the owner's Try now (`lift`) and a broker restart begin the count
again. While a rest lasts, a start is refused before a ticket is spent or an engine is asked.

**ONLY THE PLUGIN'S OWN START COUNTS.** `stretch` wraps the start from hostd's handover to the session opening; a room busy at the bridge is not the
plugin's fault, and a room that dies in the middle of a call never reaches here. A request that fails before the handover says nothing of the plugin.

**THE AGENT CAN NEITHER LIFT A REST NOR CAUSE ONE.** Lifting one is a route only the console reaches (`rooms.domain.grants`); the room stop the agent
may also call never touches this record.
"""

from __future__ import annotations

import contextlib
import math
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass

from core.types import plugin_title

__all__ = ["FAILS_BEFORE_REST", "FIRST_REST_S", "LONGEST_REST_S", "REST_CODE", "Rest", "Rests", "rest_for"]

#: How many starts in a row fail before the plugin rests, how long the first rest is, and the longest one.
FAILS_BEFORE_REST = 3
FIRST_REST_S = 5 * 60.0
LONGEST_REST_S = 60 * 60.0
#: The code of the refusal a resting plugin's start is answered with.
REST_CODE = "resting"


@dataclass(frozen=True)
class Rest:
    """A plugin that is resting: when it began and the epoch second it ends (the wire carries seconds), the failed starts in a row, and the words
    a refused start answers with."""

    plugin: str
    since: float
    until: float
    failures: int
    said: str


def rest_for(failures: int) -> float:
    """How long the plugin rests after `failures` failed starts in a row: nothing before the third, then 5 minutes, doubling to an hour."""
    if failures < FAILS_BEFORE_REST:
        return 0.0
    return min(FIRST_REST_S * 2 ** (failures - FAILS_BEFORE_REST), LONGEST_REST_S)


def _said(plugin: str, until: float) -> str:
    """The sentence a refused start carries. The time is the minute the rest is over by, in the broker's own clock."""
    over = math.ceil(until / 60) * 60
    return f"{plugin_title(plugin)} keeps failing to start; it rests until {time.strftime('%H:%M', time.localtime(over))}. Try now on its page."


class Rests:
    def __init__(self, clock: Callable[[], float] = time.time) -> None:
        self._clock = clock
        self._lock = threading.Lock()
        #: By plugin: the failed starts in a row, and the rest they brought on (kept past its end: the next failure doubles it).
        self._failures: dict[str, int] = {}
        self._rests: dict[str, Rest] = {}

    def of(self, plugin: str) -> Rest | None:
        """The plugin's rest while it lasts, else `None`."""
        with self._lock:
            rest = self._rests.get(plugin)
        return rest if rest is not None and self._clock() < rest.until else None

    def refuse(self, plugin: str, error: Callable[[str, str], Exception], *, when: bool = True) -> None:
        """Raise `error(REST_CODE, the rest's words)` while `plugin` rests and `when` (the broker names its own refusal, so this module imports none)."""
        if when and (rest := self.of(plugin)) is not None:
            raise error(REST_CODE, rest.said)

    def failed(self, plugin: str) -> Rest | None:
        """A start of `plugin` failed: the rest it brings on, if this was the third in a row or a later one."""
        with self._lock:
            count = self._failures.get(plugin, 0) + 1
            self._failures[plugin] = count
            now = self._clock()
            if not (length := rest_for(count)):
                return None
            rest = Rest(plugin, now, now + length, count, _said(plugin, now + length))
            self._rests[plugin] = rest
            return rest

    def started(self, plugin: str) -> None:
        """A start of `plugin` worked: its count begins again."""
        self.lift(plugin)

    def lift(self, plugin: str) -> bool:
        """Begin the count again, ending any rest: whether there was a count or a rest to end."""
        with self._lock:
            held = plugin in self._failures or plugin in self._rests
            self._failures.pop(plugin, None)
            self._rests.pop(plugin, None)
        return held

    @contextlib.contextmanager
    def stretch(self, plugin: str, *, own: bool, fails: Callable[[Exception], bool]) -> Iterator[None]:
        """Around the stretch of a start from hostd's handover to the session opening: a failure `fails` calls the plugin's is counted and raised again,
        and a stretch that ends well begins the count again. `own` is False for an install room, which counts nothing."""
        try:
            yield
        except Exception as exc:
            if own and fails(exc):
                self.failed(plugin)
            raise
        else:
            if own:
                self.started(plugin)
