"""The live channel — one watcher, many tabs, versions instead of payloads.

Two decisions carry this module, and both were made against a working alternative.

**1. One watcher per process, not one per client.** The earlier version of this stream opened
its own connection per subscriber and ran a query loop per subscriber. Two tabs meant two loops;
a tab left open overnight meant a loop all night. Every one of them asked the identical
question and got the identical answer, so the work scaled with the number of people
looking rather than with the amount happening — the wrong axis. Here a single task polls
and fans out, subscribers are queues, and the tenth tab costs a queue.

**2. Frames carry a VERSION, never the data.** A payload stream has to be lossless: drop
one frame under backpressure and the tab is quietly wrong until something unrelated
refreshes it. That forces unbounded queues, which turn one slow reader into a memory
leak. So the frame is `{"runs": "412:3:9001"}` — an opaque string from
`reads.revisions()` — and the browser refetches through the view's own loader when it
differs from what it last saw. Now a dropped frame costs one refresh cycle and cannot
cost correctness, which is precisely what makes a bounded drop-oldest queue safe. The
payload-shaped exception is `activity`, and it is one small ordered list that the panel
would refetch on literally every change anyway; sending it saves a round trip per tick.

**The connection refuses the immutable fallback.** `open_readonly` will happily fall back
to `immutable=1` when it cannot take the `-shm` file, and such a handle caches pages
forever: the watcher would poll twice a second and report a frozen snapshot for the life
of the process. A live channel that is permanently stale is worse than none, because
"nothing is happening" is also what it says when it is working. It fails loudly instead.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import sqlite3
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path

from core.views import reads
from core.views.surfaces import activity as activity_mod
from core.types import now_ms
from core.db.migrate import open_readonly

__all__ = ["Watcher", "watcher_for", "shutdown_all", "FRAME_NAMES",
          "StreamCapExceeded", "MAX_STREAMS_PER_CLIENT"]

logger = logging.getLogger(__name__)

# The frame vocabulary, pinned so the browser and the server can be tested against the
# same list. `hello` once on connect; `rev` and `activity` on change; `counts` for the
# badges; `ping` to keep an idle connection from being reaped by anything in between;
# `bye` once, when the server is going away.
#
# `bye` IS THE ONLY ONE THE WATCHER DOES NOT SEND. It comes from the endpoint, because
# the fact it carries is about the PROCESS and not about the database: a stream that simply
# stops is indistinguishable from a network blip, and the tab logs "live stream dropped"
# into a console nobody reads. A tab that is TOLD can reconnect on purpose, which is what
# makes an upgrade a reload instead of a mystery.
FRAME_NAMES = ("hello", "counts", "rev", "activity", "ping", "bye")

_BUSY_TICK_S = 0.5      # something is in flight: a person is watching it happen
_IDLE_TICK_S = 2.0      # nothing running: a 2s lag on "an approval arrived" is invisible
_PING_EVERY_S = 15.0
_LINGER_S = 15.0        # keep polling briefly after the last tab closes
# A poll that has not COMPLETED in this long means the feed cannot be trusted, whether it raised or hung.
# Several idle ticks, so a read that is merely slow under load is not called dead.
_FEED_STALE_S = 10.0
_QUEUE_DEPTH = 8        # bounded, drop-oldest — safe because frames are versions

# THE BACKSTOP, NOT THE FIX. `frontend/src/lib/leader.ts` is the fix — one elected tab
# holds the one stream a browser needs, so a healthy client never gets near this number.
# This exists for what a leader election cannot cover: a wedged tab that never releases
# its Web Lock and keeps reconnecting, a script driving the API directly, a client bug
# that has not shipped yet. A past outage was caused by 7 never-ending streams from one
# browser saturating Chrome's 6-per-origin pool; this refuses the connection that would
# repeat it rather than accepting an 8th subscriber onto a process that is already the
# single point every tab depends on. Sized above the leader's steady state of 1 — a tab
# closing while its replacement is still queued for the lock, or a phone and a laptop on
# the same token, both hold two at once for a moment — and well below a saturating count.
MAX_STREAMS_PER_CLIENT = 4


class StreamCapExceeded(Exception):
    """Raised by `Watcher.subscribe` when `client` already holds `MAX_STREAMS_PER_CLIENT`
    live subscriptions. The caller (the `/events/stream` endpoint) turns this into a 429
    with a sentence a person can act on — refusing loudly is the entire point: the outage
    this guards against was an 8th connection accepted onto a pool that was already the
    thing starving everything else on the page."""

    def __init__(self, client: str, held: int) -> None:
        self.client = client
        self.held = held
        super().__init__(f"{client} already holds {held} live streams "
                         f"(limit {MAX_STREAMS_PER_CLIENT})")


# `eq=False` keeps identity hashing, which is what the subscriber SET wants: two tabs with
# identical empty queues are two tabs, and value equality would silently collapse them
# into one — the second connection would then never be unsubscribed and never be fed.
@dataclass(eq=False)
class Subscription:
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=_QUEUE_DEPTH))
    dropped: int = 0
    #: Who this is, from `apiv1._base._decider` — a token fingerprint plus a client
    #: address. "" (the untracked default) never counts toward the cap: only a caller that
    #: identifies itself can be capped, which is every real caller of the guarded endpoint.
    client: str = ""

    def offer(self, frame: tuple[str, dict]) -> None:
        """Never blocks, never raises, never grows.

        Dropping the OLDEST rather than the newest is the correct direction for version
        frames: the newest strictly supersedes everything behind it, so a slow reader
        should be caught up to now, not walked forward through a backlog of stale
        versions it would immediately discard anyway.
        """
        if self.queue.full():
            with contextlib.suppress(asyncio.QueueEmpty):
                self.queue.get_nowait()
                self.dropped += 1
        with contextlib.suppress(asyncio.QueueFull):
            self.queue.put_nowait(frame)


class Watcher:
    """Polls one database; fans changes out to every subscriber in this process."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = str(db_path)
        self._subs: set[Subscription] = set()
        self._task: asyncio.Task | None = None
        self._conn: sqlite3.Connection | None = None
        # One connection, two threads: the poll loop queries via to_thread while
        # `current()` queried the same handle on the event loop thread. CPython releases
        # the GIL inside sqlite3_step, so the overlap corrupts SQLite's own state — five
        # of the six crash reports for the "browser gate segfaults" defect fault inside
        # _pysqlite_query_execute at KERN_INVALID_ADDRESS. check_same_thread=False
        # permits MOVING a connection between threads, never using it from two at once.
        # Every touch of _conn (create, query, close) now holds this lock.
        self._db_lock = threading.Lock()
        self._revisions: dict[str, str] = {}
        self._counts: dict = {}
        self.ticks = 0
        #: Set by a tick that failed, cleared by the next good one. Read through `feed_error`.
        self.last_error: str | None = None
        self._started: float | None = None       # `time.monotonic()` when the poll task last started
        self._last_good: float | None = None     # ... and when a poll last completed

    # -- lifecycle ----------------------------------------------------------------

    def _connect(self) -> sqlite3.Connection:

        # allow_immutable=False: see the module docstring. A silently-frozen watcher is
        # the one failure mode this whole design cannot tolerate.
        return open_readonly(self.db_path, allow_immutable=False)

    def subscribe(self, client: str = "") -> Subscription:
        """Register a new subscriber, or refuse with `StreamCapExceeded`.

        Checked BEFORE the listener is created — a refused caller must never be
        counted, or the cap would ratchet down as reconnect attempts pile up against it.
        """
        if client:
            held = sum(1 for sub in self._subs if sub.client == client)
            if held >= MAX_STREAMS_PER_CLIENT:
                raise StreamCapExceeded(client, held)
        sub = Subscription(client=client)
        self._subs.add(sub)
        self.ensure_running()
        return sub

    def ensure_running(self) -> None:
        """Start the poll task unless it is running. The endpoint calls this whenever a stream has been
        quiet, so a task that ended is back within one ping and not at the next new tab."""
        if self._task is None or self._task.done():
            self._started = time.monotonic()
            self._last_good = None                  # the age of a task that ended says nothing of this one's first poll
            self._task = asyncio.get_running_loop().create_task(self._run())

    @property
    def feed_error(self) -> str | None:
        """Why a tab cannot trust what this watcher has told it, or None. The endpoint puts it on `hello` and stops
        pinging while it is set, so a tab reads "live" only over a feed that is working.

        Two ways to stop working, one check. A tick that RAISED says so in `last_error`. One that HUNG (a read stuck
        behind a saturated thread pool, a lock) raises nothing and never sets it, so it is told by the age of the last
        poll that completed."""
        if self.last_error is not None:
            return self.last_error
        since = self._last_good if self._last_good is not None else self._started
        if since is not None and time.monotonic() - since > _FEED_STALE_S:
            return f"no poll has completed in {_FEED_STALE_S:.0f} s"
        return None

    def unsubscribe(self, sub: Subscription) -> None:
        self._subs.discard(sub)

    async def aclose(self) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task
            self._task = None
        self._close_conn()

    # -- the poll loop ------------------------------------------------------------

    def _fanout(self, name: str, payload: dict) -> None:
        for sub in list(self._subs):
            sub.offer((name, payload))

    def _close_conn(self) -> None:
        with self._db_lock:
            if self._conn is not None:
                with contextlib.suppress(sqlite3.Error):
                    self._conn.close()
                self._conn = None

    def _ensure_conn(self) -> None:
        with self._db_lock:
            if self._conn is None:
                self._conn = self._connect()

    def _read_unlocked(self) -> tuple[dict[str, str], dict]:
        """The raw queries. Callers hold _db_lock; nothing else may call this."""
        assert self._conn is not None
        return reads.revisions(self._conn), activity_mod.counts(self._conn)

    def _read(self) -> tuple[dict[str, str], dict]:
        with self._db_lock:
            return self._read_unlocked()

    def _snapshot(self) -> dict:
        with self._db_lock:
            assert self._conn is not None
            return activity_mod.snapshot(self._conn)

    async def _run(self) -> None:
        idle_since: float | None = None
        last_ping = 0.0
        loop = asyncio.get_running_loop()

        try:
            while True:
                if not self._subs:
                    # Linger rather than tear down: a hash-navigation reconnects within
                    # milliseconds, and re-establishing a SQLite handle per navigation is
                    # pure cost for no safety.
                    idle_since = idle_since if idle_since is not None else loop.time()
                    if loop.time() - idle_since > _LINGER_S:
                        break
                else:
                    idle_since = None

                try:
                    await asyncio.to_thread(self._ensure_conn)
                    revisions, counts = await asyncio.to_thread(self._read)
                    if self.feed_error is not None:
                        # A tab was told the feed is failing and is waiting for a ping to go live on: the first
                        # good poll sends it at once, not up to 15 s from now.
                        last_ping = 0.0
                    self.last_error = None
                    self._last_good = time.monotonic()
                    self.ticks += 1
                    changed = {k: v for k, v in revisions.items() if self._revisions.get(k) != v}
                    if changed:
                        self._revisions = revisions
                        self._fanout("rev", {"v": changed, "ts": now_ms()})

                    if counts != self._counts:
                        self._counts = counts
                        self._fanout("counts", {**counts, "ts": now_ms()})

                    if "activity" in changed and self._subs:
                        snap = await asyncio.to_thread(self._snapshot)
                        self._fanout("activity", snap)
                except Exception as exc:
                    # ANYTHING a tick raises, not only `sqlite3.Error`: a migration, a checkpoint, a
                    # failed open or a bad row must cost one tick, never the task. A dead task is
                    # invisible from outside: the endpoint keeps pinging, so every tab reads "live"
                    # over a feed that has stopped.
                    said = f"{type(exc).__name__}: {exc}"
                    if said != self.last_error:
                        logger.warning("live watcher tick failed (%s); retrying", said)
                    self.last_error = said
                    last_ping = 0.0
                    # The activity revision was recorded as seen before its snapshot failed; take it
                    # back so the next tick announces it again.
                    self._revisions.pop("activity", None)
                    self._close_conn()
                    await asyncio.sleep(_IDLE_TICK_S)
                    continue

                now = loop.time()
                if now - last_ping >= _PING_EVERY_S:
                    last_ping = now
                    self._fanout("ping", {"ts": now_ms(), "ticks": self.ticks})

                busy = bool(counts.get("busy"))
                await asyncio.sleep(_BUSY_TICK_S if busy else _IDLE_TICK_S)
        except asyncio.CancelledError:
            raise
        finally:
            self._close_conn()

    # -- what a fresh subscriber needs before the first change ----------------------

    def current(self) -> tuple[dict[str, str], dict]:
        """Revisions and counts for a fresh subscriber, without ever racing the poller.

        A tab that connects between two changes would otherwise sit blank until something
        happened — which, on a quiet system, is a long time to look like a bug.

        This runs on the event loop thread while the poll loop queries from worker
        threads, and it used to query the shared connection anyway — that overlap is
        the same gate segfault described above, the one that passed on retry. Now it
        TRIES the lock: if a poll
        tick is in flight, the poller's cache is at most one tick (≤2s) stale and every
        frame after it is a version the tab refetches through, so the cache is the
        correct answer, not a compromise. Blocking the event loop to wait would stall
        every stream for a read whose result we already hold.
        """
        if not self._db_lock.acquire(blocking=False):
            return dict(self._revisions), dict(self._counts)
        try:
            if self._conn is None:
                self._conn = self._connect()
            try:
                revisions, counts = self._read_unlocked()
            except sqlite3.Error:
                return dict(self._revisions), dict(self._counts)
            self._revisions, self._counts = revisions, counts
            return revisions, counts
        finally:
            self._db_lock.release()


_WATCHERS: dict[str, Watcher] = {}


def watcher_for(db_path: str | Path) -> Watcher:
    """The process's watcher for this database, created once.

    Keyed by path rather than held on `app.state` so that the CLI, a test's TestClient
    and the server all land on the same object for the same file — two watchers on one
    database are not wrong, merely twice the cost for identical answers.
    """
    key = str(db_path)
    found = _WATCHERS.get(key)
    if found is None:
        found = _WATCHERS[key] = Watcher(key)
    return found


async def shutdown_all() -> None:
    for watcher in list(_WATCHERS.values()):
        await watcher.aclose()
    _WATCHERS.clear()
