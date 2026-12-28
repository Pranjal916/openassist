"""What the SSE routes share that is about the stream and not about any one route.

The chat stream, the followed-run stream and the live stream each have a connection that can go quiet
without anyone being at fault (a long tool call, a model thinking) and a browser that cannot tell
that from a connection that died. This is the half the server owns: say something while it is quiet.
The browser's half is `readSSE`'s idle timeout (`STALL_MS` in `frontend/src/kernel/lib/api.ts`), which
`tests/contract/test_stream_frame_lockstep.py` holds to a multiple of every interval here.
"""

from __future__ import annotations

import asyncio

__all__ = ["STREAM_PING_S", "heartbeat"]

#: How often a chat or run stream says it is still there while the run is quiet. The browser reads
#: three missed in a row as a dead connection, so this is a third of that; the live stream pings at
#: the same pace (`live._PING_EVERY_S`).
STREAM_PING_S = 15.0


async def heartbeat(frames, *, every: float):
    """The frames of `frames`, and `None` for every `every` seconds that pass without one.

    The source is read to its end, and closed, in ONE task of its own: the room's stream opens an HTTP
    client on its first read and closes it on its last, and those must not land in different tasks
    (`runs._from_the_room`). A reader that leaves early cancels that task, so the run's subscription is
    released with it. A failure in the source reaches the reader as it would have without this."""
    queue: asyncio.Queue = asyncio.Queue(maxsize=1)
    finished = object()

    async def pump() -> None:
        try:
            async for frame in frames:
                await queue.put((frame, None))
            await queue.put(finished)
        except Exception as exc:
            await queue.put((None, exc))
        finally:
            try:
                await frames.aclose()
            except Exception:
                pass

    pumping = asyncio.ensure_future(pump())
    try:
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=every)
            except TimeoutError:
                yield None
                continue
            if item is finished:
                return
            frame, failure = item
            if failure is not None:
                raise failure
            yield frame
    finally:
        pumping.cancel()
        # GATHERED, NOT SUPPRESSED: the pump's own cancellation comes back as a result, while a cancel aimed
        # at the reader's task while it waits here still reaches it.
        await asyncio.gather(pumping, return_exceptions=True)
