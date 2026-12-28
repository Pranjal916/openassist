"""One run's turn frames (`TURN_FRAMES`) into one chat, streamed by edit (`app/stream.py`).

The message shows the answer's words as they come, the current model call's only, so a tool step between two calls starts the text
over; the end (`done`, or `error`) edits it to the run's final text. A run that stops for the owner (a card, a plan) ends with a line
sending them to the browser: a card is decided there until approvals reach channels. The frames are read by name, the wire's contract,
never by the module that publishes them.
"""

from __future__ import annotations

from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from typing import Any

from core.channels.app.stream import Stream
from core.channels.domain.outbound import Sent
from core.channels.domain.refs import ChatRef
from core.channels.ports import Channel, Clock

__all__ = ["ANSWER", "HELD", "HELD_EVERY_S", "IN_THE_BROWSER", "STOPPED", "final_text", "render"]

#: The delta label of the run's own answer (`core.security.metered.ANSWER`); every other label is the control plane's machinery.
ANSWER = "answer"
IN_THE_BROWSER = "It is waiting for you in the browser: open OpenAssist to approve or deny it."
STOPPED = "Stopped."
#: What the end says when the run said nothing at all.
NOTHING = "(no answer)"
#: What the chat is left with when the answer's conversation or space is no longer the one the console filed: nothing more of it goes out.
HELD = "This conversation was moved to another space outside OpenAssist while it answered, so the answer is not sent here. Open OpenAssist to read it."
#: How often, at most, a streaming answer asks whether it still answers where the console filed it; the end always asks.
HELD_EVERY_S = 1.0


def final_text(name: str, payload: Mapping[str, Any]) -> str:
    """The chat's last word for a run that ended with frame `name`."""
    output = str(payload.get("output") or "").strip()
    if name == "error":
        return f"{output}\n\nThe turn failed: {payload.get('error') or 'no reason given'}".strip()
    status = str(payload.get("status") or "")
    if status.startswith("needs_"):
        return f"{output}\n\n{IN_THE_BROWSER}".strip()
    if status == "cancelled":
        # A restart's stop says so (`core.runs.stopfacts`, `restart`): the owner pressed nothing.
        stopped = payload.get("stopped")
        says = stopped.get("says") if isinstance(stopped, Mapping) and stopped.get("restart") else None
        return f"{output}\n\n{says or STOPPED}".strip()
    return output or NOTHING


async def render(frames: AsyncIterator[tuple[str, Any]], channel: Channel, to: ChatRef, clock: Clock,
                 held: Callable[[], Awaitable[bool]] | None = None) -> tuple[Sent, ...]:
    """`held` says whether the run still answers where the console filed it (`Threads.still_filed`): asked before an edit at most every
    `HELD_EVERY_S` and always before the end, and once it says no, the message is edited to `HELD` and nothing more goes out."""
    stream = Stream(channel, to, clock)
    await stream.start()
    block, text = None, ""
    asked: float | None = None

    async def holds(*, final: bool = False) -> bool:
        nonlocal asked
        if held is None or not final and asked is not None and clock.now() - asked < HELD_EVERY_S:
            return True
        asked = clock.now()
        return await held()

    async for name, payload in frames:
        if name == "delta" and isinstance(payload, Mapping) and payload.get("label") == ANSWER:
            if payload.get("block") != block:
                block, text = payload.get("block"), ""
            text += str(payload.get("text") or "")
            if not await holds():
                return await stream.finish(HELD)
            await stream.update(text)
        elif name in ("done", "error"):
            if not await holds(final=True):
                return await stream.finish(HELD)
            return await stream.finish(final_text(name, payload if isinstance(payload, Mapping) else {}))
    return await stream.finish(text or NOTHING if await holds(final=True) else HELD)
