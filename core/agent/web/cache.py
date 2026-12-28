"""Pages a chat fetched in the last 15 minutes, in memory, never on disk.

A second question is one reader call and no fetch, but never one fewer decision: the sentinel is still
asked. Keyed by chat and its latest Start clean; bounded by `MOST_PAGES` and `MOST_BYTES`, oldest first."""

from __future__ import annotations

import threading
import time
from collections import OrderedDict
from typing import Any

__all__ = ["KEEP_S", "MOST_BYTES", "MOST_PAGES", "PAGES", "Pages"]

KEEP_S = 15 * 60
MOST_PAGES = 20
MOST_BYTES = 16_000_000


class Pages:
    """`(chat, url)` to the gateway's answer for that fetch (`gateway_client.Run`), kept `KEEP_S`."""

    def __init__(self) -> None:
        self._kept: OrderedDict[tuple[str, str], tuple[float, Any]] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, chat: str, url: str) -> Any | None:
        with self._lock:
            held = self._kept.get((chat, url))
            if held is None:
                return None
            if time.monotonic() - held[0] > KEEP_S:
                del self._kept[(chat, url)]
                return None
            return held[1]

    def put(self, chat: str, url: str, run: Any) -> None:
        with self._lock:
            self._kept.pop((chat, url), None)
            self._kept[(chat, url)] = (time.monotonic(), run)
            while len(self._kept) > MOST_PAGES or (len(self._kept) > 1 and self._bytes() > MOST_BYTES):
                self._kept.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._kept.clear()

    def __len__(self) -> int:
        return len(self._kept)

    def _bytes(self) -> int:
        return sum(len(getattr(run, "body", "") or "") for _at, run in self._kept.values())


#: The agent's one cache.
PAGES = Pages()
