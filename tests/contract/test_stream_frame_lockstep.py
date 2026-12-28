"""The stream's frames, held across the Python/TypeScript seam."""

from __future__ import annotations

import re
from pathlib import Path

from tests import tree

ROOT = Path(__file__).resolve().parents[2]
SRC = ROOT / "frontend" / "src"
CHAT_FRAMES = SRC / "kernel" / "lib" / "chatframes.ts"
CHAT_TURN = SRC / "kernel" / "lib" / "useChatTurn.ts"
# The hook's siblings: the per-turn sink and the run-following transport it imports.
CHAT_TURN_PARTS = (SRC / "kernel" / "lib" / "turnsink.ts", SRC / "kernel" / "lib" / "runfollow.ts")


def _strip_comments(text: str) -> str:
    """Block and line comments out. The rules are about code — a lint that fires on a comment explaining the rule teaches people to stop writing the comment."""
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"^\s*//.*$", "", text, flags=re.M)


def test_the_rev_frame_is_unwrapped_the_way_the_server_wraps_it():
    """Matching frame names is not enough — the payload has a shape too, and this is the bug that proved it."""
    live = (ROOT / "core" / "views" / "surfaces" / "live.py").read_text(encoding="utf-8")
    stream = (SRC / "kernel" / "lib" / "stream.tsx").read_text(encoding="utf-8")

    # Server side: the envelope is real, so the client is obliged to open it.
    assert re.search(r'_fanout\(\s*"rev"\s*,\s*\{\s*"v"\s*:', live), "core/views/surfaces/live.py no longer wraps the rev payload in `v`; frontend/src/kernel/lib/stream.tsx moves with it"

    handler = _strip_comments(stream)
    rev = handler.split('"rev"', 1)[1][:400] if '"rev"' in handler else ""
    assert rev, "stream.tsx no longer handles the rev frame at all"
    assert ".v" in rev or "['v']" in rev or '["v"]' in rev, "stream.tsx handles `rev` without unwrapping `.v`"


def test_the_stream_frame_vocabulary_is_pinned_on_both_sides_of_the_seam():
    """The cross-seam rule neither toolchain can hold, and the most valuable pin in this file after the bundle hash."""
    from core.views.surfaces.live import FRAME_NAMES

    apiv1 = tree.source("core/api/v1")
    stream_src = _strip_comments((SRC / "kernel" / "lib" / "stream.tsx").read_text(encoding="utf-8"))
    chat_src = _strip_comments(CHAT_TURN.read_text(encoding="utf-8")
                               + "".join(p.read_text(encoding="utf-8") for p in CHAT_TURN_PARTS)
                               + CHAT_FRAMES.read_text(encoding="utf-8"))

    # ---- the live stream ------------------------------------------------------------
    live = apiv1[apiv1.index("async def frames()"):apiv1.index("watcher.unsubscribe(sub)")]
    served = set(re.findall(r'_sse\("(\w+)"', live))
    assert served, "the /events/stream endpoint emits nothing the regex can see"
    assert served <= set(FRAME_NAMES), (
        f"{sorted(served - set(FRAME_NAMES))} are emitted by /events/stream but are not in "
        f"core.views.surfaces.live.FRAME_NAMES, which is the list the browser is tested against")

    handled = set(re.findall(r'event === "(\w+)"', stream_src))
    assert handled, "stream.tsx handles no frames at all"
    assert handled <= set(FRAME_NAMES), (
        f"stream.tsx handles {sorted(handled - set(FRAME_NAMES))}, which the server never "
        f"sends — a rename happened on one side only")
    # The three that carry state the UI cannot work without. `activity` and `ping` are
    # deliberately unhandled: ping is a keepalive, activity is fetched through its own loader.
    for frame in ("hello", "counts", "rev"):
        assert frame in handled, (
            f"nothing subscribes to the {frame!r} frame — the server pushes it and the tab "
            f"ignores it, which is a live stream that does not make anything live")

    # ---- the chat turn: published by `core.agent.loop.runbus`, since a run outlives the response ----
    start = apiv1.index('@guarded.post("/sessions/{session_id}/chat")')
    turn = apiv1[start:apiv1.index('media_type="text/event-stream"', start)]
    runbus_src = (ROOT / "core" / "agent" / "loop" / "runbus.py").read_text(encoding="utf-8")
    published = set(re.findall(r'publish\(trace_id, "(\w+)"', runbus_src))
    assert published, "core/agent/loop/runbus.py publishes nothing the regex can see"
    # The replay path yields frames directly (the `lost` frame), not through publish().
    replayed = set(re.findall(r'yield \("(\w+)"', runbus_src))
    emitted = set(re.findall(r'_sse\("(\w+)"', turn)) | published | replayed
    assert emitted, "the chat endpoint emits nothing the regex can see"

    # `(?<![\w.])` so `error.name === "AbortError"` — a DOMException, not a frame — does not
    # read as a fifth frame the server forgot to send.
    switched = set(re.findall(r'(?<![\w.])name === "(\w+)"', chat_src))
    assert emitted == switched, (
        f"the chat turn's frame vocabulary disagrees across the seam. The server sends "
        f"{sorted(emitted)}; Chat.tsx handles {sorted(switched)}. Server-only frames are "
        f"dropped silently mid-turn; client-only frames are branches that can never run.")


def test_the_browsers_idle_timeout_is_three_of_every_servers_pings():
    """`readSSE` takes a stream that says nothing for `STALL_MS` for a dead connection, and every server stream promises a ping inside a third of that."""
    from core.api.v1._streams import STREAM_PING_S
    from core.api.v1.runs import _ENDPOINT_PING_S
    from core.views.surfaces.live import _PING_EVERY_S

    api = (SRC / "kernel" / "lib" / "api.ts").read_text(encoding="utf-8")
    found = re.search(r"export const STALL_MS = ([\d_]+);", api)
    assert found, "api.ts no longer declares STALL_MS in the shape this test reads"
    stall_s = int(found.group(1).replace("_", "")) / 1000
    slowest = max(STREAM_PING_S, _PING_EVERY_S, _ENDPOINT_PING_S)
    assert stall_s >= 3 * slowest, (
        f"the browser gives up on a quiet stream after {stall_s:.0f} s, but the servers ping every "
        f"{slowest:.0f} s: less than three pings fit inside it")
