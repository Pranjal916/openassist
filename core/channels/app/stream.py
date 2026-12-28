"""An answer streamed into one message by edits, paced by `domain/pacing.py`, and ended byte-equal to the final text.

The end edits the message to the final text when it fits, or to its first piece and sends the rest in order, or to a note with the
answer as a file past `FILE_PAST_PIECES`. Once editing has stopped (three rate limits, or a final edit that failed) the end sends only
what the message does not already show, so what the reader has is still the answer and nothing twice.
"""

from __future__ import annotations

from core.channels.app.deliver import FILE_NOTE, attach, deliver, send_pieces, waited
from core.channels.domain.outbound import Body, Sent
from core.channels.domain.pacing import Pace, due, edited, tail
from core.channels.domain.ratelimit import MAX_WAIT_S
from core.channels.domain.refs import ChatRef, MessageRef
from core.channels.domain.split import FILE_PAST_PIECES, split
from core.channels.ports import Channel, Clock

__all__ = ["PLACEHOLDER", "Stream"]

PLACEHOLDER = "…"


class Stream:
    def __init__(self, channel: Channel, to: ChatRef, clock: Clock) -> None:
        self._channel, self._to, self._clock = channel, to, clock
        self._pace = Pace()
        self._msg: MessageRef | None = None

    @property
    def message(self) -> MessageRef | None:
        return self._msg

    async def start(self) -> Sent:
        posted = self._clock.now()

        async def post() -> Sent:
            nonlocal posted
            posted = self._clock.now()             # the pace runs from when the placeholder was posted, not from when the answer came back
            return await self._channel.send(self._to, Body(PLACEHOLDER))

        sent = await waited(post, self._clock)
        if sent.ok and sent.message is not None and self._channel.limits.edits:
            self._msg = sent.message
            self._pace = Pace(shown=PLACEHOLDER, last_s=posted)
        return sent

    async def update(self, text: str) -> None:
        """Show `text` if an edit may go now; otherwise skip it (a later update or the end carries it). A rate limit is a strike, never a wait."""
        now = self._clock.now()
        if self._msg is None or not due(self._pace, text, now, self._channel.limits):
            return
        sent = await self._channel.edit(self._msg, text, final=False)
        self._pace = edited(self._pace, text, now, sent, self._channel.limits)

    async def finish(self, final: str) -> tuple[Sent, ...]:
        if self._msg is None:
            return await deliver(self._channel, self._to, final, self._clock)
        if self._pace.stopped or not await self._settle():
            return await self._tail(final)
        pieces = split(final, self._channel.limits.max_chars)
        many = len(pieces) > FILE_PAST_PIECES and self._channel.limits.files
        head = FILE_NOTE if many else pieces[0].shown
        msg = self._msg
        sent = await waited(lambda: self._channel.edit(msg, head, final=True), self._clock)
        if not sent.ok:
            return (sent, *await self._tail(final))
        if many:
            return (sent, await attach(self._channel, self._to, final, self._clock))
        return (sent, *await send_pieces(self._channel, self._to, pieces[1:], self._clock))

    async def _settle(self) -> bool:
        """Wait until the last edit is `min_edit_s` old and any rate limit has passed; False when that is past `MAX_WAIT_S`."""
        now, last = self._clock.now(), self._pace.last_s
        ready = max(self._pace.not_before_s, (last + self._channel.limits.min_edit_s) if last is not None else now)
        wait = ready - now
        if wait > MAX_WAIT_S:
            return False
        if wait > 0:
            await self._clock.sleep(wait)
        return True

    async def _tail(self, final: str) -> tuple[Sent, ...]:
        rest = tail(self._pace, final)
        if rest is None:
            return await deliver(self._channel, self._to, final, self._clock)
        return await deliver(self._channel, self._to, rest, self._clock) if rest else ()
