"""Sending a whole text to a chat: split into pieces in order, or one `.md` file past `FILE_PAST_PIECES`, each send waited out on a rate
limit up to `MAX_WAIT_S` in all and then reported. A failed piece stops the rest: the reader sees a gap's start, never a hole in the middle.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from functools import partial

from core.channels.domain.outbound import Body, OutFile, Sent
from core.channels.domain.ratelimit import wait_for
from core.channels.domain.refs import ChatRef
from core.channels.domain.split import FILE_NAME, FILE_PAST_PIECES, Piece, split
from core.channels.ports import Channel, Clock

__all__ = ["FILE_NOTE", "attach", "deliver", "send_pieces", "waited"]

FILE_NOTE = f"The answer is long, so it is attached as {FILE_NAME}."


async def deliver(channel: Channel, to: ChatRef, text: str, clock: Clock) -> tuple[Sent, ...]:
    pieces = split(text, channel.limits.max_chars)
    if len(pieces) > FILE_PAST_PIECES and channel.limits.files:
        return (await attach(channel, to, text, clock, note=FILE_NOTE),)
    return await send_pieces(channel, to, pieces, clock)


async def attach(channel: Channel, to: ChatRef, text: str, clock: Clock, *, note: str = "") -> Sent:
    """`text` as one `FILE_NAME` file, with `note` as the message's words."""
    body = Body(note, file=OutFile(FILE_NAME, text.encode()))
    return await waited(lambda: channel.send(to, body), clock)


async def send_pieces(channel: Channel, to: ChatRef, pieces: Sequence[Piece], clock: Clock) -> tuple[Sent, ...]:
    out: list[Sent] = []
    for piece in pieces:
        sent = await waited(partial(channel.send, to, Body(piece.shown)), clock)
        out.append(sent)
        if not sent.ok:
            break
    return tuple(out)


async def waited(call: Callable[[], Awaitable[Sent]], clock: Clock) -> Sent:
    """`call`, again after each rate limit while the waits add up to no more than `MAX_WAIT_S`; then its last answer."""
    spent = 0.0
    while True:
        sent = await call()
        wait = wait_for(sent, spent)
        if wait is None:
            return sent
        await clock.sleep(wait)
        spent += wait
