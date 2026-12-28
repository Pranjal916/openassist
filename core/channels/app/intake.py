"""The sink every adapter delivers to: the owner check, the dedupe, the drop counts and the ring the console reads.

One intake serves every platform: each adapter is handed `sink_for(its platform)`, and an event that names another platform is a drop,
so which platform an event arrived on is the host's fact, never the adapter's claim. A message or a press is kept only when `authority`
says it is the owner's under that platform's `Binding` and it was not seen before (`inbound.event_key`). Everything else is a count by
reason and nothing more: no body is kept.

The ring is memory only and holds the last `RING` events of this run (`epoch`, minted per intake). A read after a cursor of this run
drops what the cursor has passed (the console is the one reader), and a cursor of another run reads this one from its start.
"""

from __future__ import annotations

import secrets
from collections import Counter, OrderedDict, deque
from collections.abc import Callable, Iterable
from dataclasses import replace

from core.channels.domain.authority import Drop, authority
from core.channels.domain.binding import Binding
from core.channels.domain.inbound import Answer, Cursor, Event, Events, Inbound, Numbered, Status, event_key
from core.channels.ports import Sink

__all__ = ["RING", "SEEN", "STATUS_DETAIL", "Intake"]

RING = 256
#: The most of a status's detail kept: an adapter's own words about its connection, never an SDK's error text at length.
STATUS_DETAIL = 120
#: How many keys the dedupe remembers; a platform redelivers within minutes, not thousands of messages later.
SEEN = 4096


class Intake:
    def __init__(self, bindings: Iterable[Binding] = (), *, ring: int = RING) -> None:
        self.epoch = secrets.token_hex(8)
        self._bindings = {b.platform: b for b in bindings}
        self._ring: deque[Numbered] = deque(maxlen=ring)
        self._seq = 0
        self._seen: OrderedDict[str, None] = OrderedDict()
        self.drops: Counter[str] = Counter()
        #: Called after each event is kept: the host's wake-up for a reader waiting on the ring.
        self.on_keep: Callable[[], None] | None = None

    def bind(self, binding: Binding) -> None:
        """Enrol `binding.platform`'s owner, replacing what was enrolled for it."""
        self._bindings[binding.platform] = binding

    def unbind(self, platform: str) -> None:
        self._bindings.pop(platform, None)

    def binding(self, platform: str) -> Binding | None:
        return self._bindings.get(platform)

    def sink_for(self, platform: str) -> Sink:
        """The sink one platform's adapter delivers to."""
        def sink(event: Event) -> None:
            self._take(platform, event)
        return sink

    def events(self, after: Cursor) -> Events:
        if after.epoch != self.epoch:
            items = tuple(self._ring)
            return Events(self.epoch, items, gap=bool(items) and items[0].seq > 1)
        while self._ring and self._ring[0].seq <= after.seq:
            self._ring.popleft()
        items = tuple(self._ring)
        lost = (items[0].seq if items else self._seq + 1) > after.seq + 1
        return Events(self.epoch, items, gap=lost)

    def _take(self, platform: str, event: Event) -> None:
        if isinstance(event, Status):
            if event.platform != platform:
                self.drops[Drop.PLATFORM.value] += 1
                return
            self._keep(replace(event, detail=event.detail[:STATUS_DETAIL]))
            return
        if event.chat.platform != platform:
            self.drops[Drop.PLATFORM.value] += 1
            return
        verdict = authority(self._bindings.get(platform) or Binding(platform, ""), event.sender, event.chat)
        if verdict.drop is not None:
            self.drops[verdict.drop.value] += 1
            return
        if not self._first(event):
            self.drops[Drop.DUPLICATE.value] += 1
            return
        self._keep(event)

    def _first(self, event: Inbound | Answer) -> bool:
        key = event_key(event)
        if key in self._seen:
            return False
        self._seen[key] = None
        while len(self._seen) > SEEN:
            self._seen.popitem(last=False)
        return True

    def _keep(self, event: Event) -> None:
        self._seq += 1
        self._ring.append(Numbered(self._seq, event))
        if self.on_keep is not None:
            self.on_keep()
