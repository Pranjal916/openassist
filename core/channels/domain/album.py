"""An album (Telegram's `media_group_id`) is one message to the owner: its parts are held until the group has been quiet `QUIET_S`, or `CAP_S` since
its first part, then given as one `Inbound`: every part's caption in order, every part's file named, so the turn reads "3 files not read: …" once.

Pure state over a clock the caller reads: no timer lives here. A group is one chat, one sender and one group id, so another sender's album in the
same chat is its own. A part that arrives after its group went out starts a group of its own; a part this client already gave is dropped. Across a
reconnect the adapter starts a new `Albums`, so there the intake's and the pump's event-key checks stop a replay (the merged message keeps its
first part's id).
"""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Sequence
from dataclasses import dataclass, field, replace

from core.channels.domain.commands import command_of
from core.channels.domain.inbound import Inbound, Outside

__all__ = ["CAP_S", "QUIET_S", "Albums", "merged"]

#: The wait after an album's latest part, and the longest the first part waits at all (a steady trickle still goes out).
QUIET_S = 1.5
CAP_S = 5.0
#: How many given parts the replay check remembers: a reconnect replays minutes of updates, not thousands.
GIVEN = 512


@dataclass
class _Group:
    first_s: float
    last_s: float
    parts: list[Inbound] = field(default_factory=list)

    @property
    def due_s(self) -> float:
        return min(self.last_s + QUIET_S, self.first_s + CAP_S)


def merged(parts: Sequence[Inbound]) -> Inbound:
    """The parts of one album as one message: the first part's id, sender and place, the captions joined by a newline, every file, and the quoted or
    forwarded kinds once (each part of a reply is a reply to the same message)."""
    first = parts[0]
    text = "\n".join(p.text.strip() for p in parts if p.text.strip())
    kinds = tuple(dict.fromkeys(k for p in parts for k in p.outside.kinds))
    outside = Outside(max(p.outside.count for p in parts), kinds)
    return replace(first, text=text, outside=outside, attachments=tuple(a for p in parts for a in p.attachments), command=command_of(text))


class Albums:
    def __init__(self) -> None:
        self._held: dict[tuple[str, str, str], _Group] = {}
        self._given: OrderedDict[tuple[str, str], None] = OrderedDict()

    def hold(self, key: tuple[str, str, str], part: Inbound, now_s: float) -> None:
        """`part` joins the group `key` (chat, sender, group id) and moves its quiet window on."""
        if (key[0], part.event_id) in self._given:
            return
        group = self._held.setdefault(key, _Group(now_s, now_s))
        if all(p.event_id != part.event_id for p in group.parts):
            group.parts.append(part)
            group.last_s = now_s

    def due(self, now_s: float) -> list[Inbound]:
        """Each group whose window has closed, as one message, the one that waited longest first."""
        closed = sorted((k for k, g in self._held.items() if g.due_s <= now_s), key=lambda k: self._held[k].first_s)
        out = []
        for key in closed:
            group = self._held.pop(key)
            for part in group.parts:
                self._given[(key[0], part.event_id)] = None
            out.append(merged(group.parts))
        while len(self._given) > GIVEN:
            self._given.popitem(last=False)
        return out

    def wake_s(self) -> float | None:
        """When the next group's window closes, or None with nothing held."""
        return min((g.due_s for g in self._held.values()), default=None)

    def drop(self) -> list[Inbound]:
        """Every group still held, as one message each, and none held after: the caller gives them out now or never."""
        out = [merged(g.parts) for _, g in sorted(self._held.items(), key=lambda kv: kv[1].first_s)]
        self._held.clear()
        return out
