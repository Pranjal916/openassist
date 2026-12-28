"""The console's reads of the broker for a plugin's page: the last start refusal, the rest a plugin's failing starts have brought on, and the engine's runtimes.

The refusal record and the rest are the broker's alone, read in one ask. Both are page extras, so a down or odd broker gives nothing. A rest is the more
current of the two and the one the owner can act on (Try now), so a page that has both draws it. The runtimes list is served from cache and refreshed off
the request after `RUNTIMES_FRESH_S` (`test_plugins_pages.py`).
"""

from __future__ import annotations

import math
import threading
import time
from typing import Any

from core.plugins.ports import StartRefusal
from core.sandbox.rooms import RoomsBroker, RoomsError

__all__ = ["BrokerRefusals", "BrokerRuntimes", "REST_CODE", "RUNTIMES_FRESH_S"]

#: The code of a start the broker refused because the plugin is resting (`core/rooms/app/rests.py`, which the console may not import).
REST_CODE = "resting"

#: How long a runtimes list is served before it is asked for again: a runtime comes with the engine's install, not with a page.
RUNTIMES_FRESH_S = 300.0
#: How long a page with no list yet waits for the first answer before it says none.
FIRST_WAIT_S = 0.1


def _refusal(found: dict[str, Any] | None) -> StartRefusal | None:
    if found is None:
        return None
    at, code, sentence = found.get("at"), found.get("code"), found.get("sentence")
    if isinstance(at, bool) or not isinstance(at, int | float) or not math.isfinite(at):
        return None
    if not (isinstance(code, str) and code and isinstance(sentence, str) and sentence):
        return None
    return StartRefusal(round(at * 1000), code, sentence)


def _rest(found: Any) -> StartRefusal | None:
    """The broker's rest as a refusal that carries its end: `since` and `until` are epoch seconds, `until` whole ones."""
    if not isinstance(found, dict):
        return None
    since, until, sentence = found.get("since"), found.get("until"), found.get("sentence")
    if isinstance(since, bool) or isinstance(until, bool) or not isinstance(since, int) or not isinstance(until, int) or not (isinstance(sentence, str) and sentence):
        return None
    return StartRefusal(since * 1000, REST_CODE, sentence, until)


class BrokerRefusals:
    def __init__(self, client: RoomsBroker | None = None) -> None:
        self._client = client or RoomsBroker()

    def last(self, plugin: str) -> StartRefusal | None:
        try:
            read = self._client.starts(plugin)
        except (RoomsError, OSError):
            return None
        return _rest(read.get("rest")) or _refusal(read.get("refusal") if isinstance(read.get("refusal"), dict) else None)


class BrokerRuntimes:
    #: `(when, list)` of the last answer, shared by every page read; a failed ask keeps the one before it.
    kept: tuple[float, tuple[str, ...]] | None = None
    _asking = threading.Lock()

    def __init__(self, client: RoomsBroker | None = None) -> None:
        self._client = client or RoomsBroker()

    def __call__(self) -> tuple[str, ...] | None:
        kept = BrokerRuntimes.kept
        if (kept is None or time.monotonic() - kept[0] > RUNTIMES_FRESH_S) and BrokerRuntimes._asking.acquire(blocking=False):
            asking = threading.Thread(target=self._ask, name="broker-runtimes", daemon=True)
            asking.start()
            if kept is None:
                asking.join(FIRST_WAIT_S)
        kept = BrokerRuntimes.kept
        return kept[1] if kept is not None else None

    def _ask(self) -> None:
        try:
            BrokerRuntimes.kept = (time.monotonic(), self._client.runtimes())
        except (RoomsError, OSError):
            pass
        finally:
            BrokerRuntimes._asking.release()
