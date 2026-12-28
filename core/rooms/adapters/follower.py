"""A room's smokescreen log, read as it is written, into the `SqliteEgress`.

The engine opens the proxy's stderr log before the room exists; one daemon thread frames and records it. Room output
is never followed. A stream ending while the room is up is a `gap` row and the room is stopped; one that cannot open
refuses the start. No docker-py here.
"""

from __future__ import annotations

import contextlib
import sys
import threading
from collections.abc import Callable, Iterable, Iterator
from typing import Any, TYPE_CHECKING

from core.rooms.domain import crossing
from core.rooms.domain.crossing import Close, Decision, Skipped
from core.rooms.ports import EngineError

if TYPE_CHECKING:
    from core.rooms.adapters.egressdb import SqliteEgress

__all__ = ["DRAIN_S", "Follower", "Followers", "feed", "halt", "intact"]

#: How long a stop waits for the follower to reach the end of a stopped proxy's log.
DRAIN_S = 10.0


def halt(proxy: Any, grace_s: int) -> None:
    """SIGTERM, and the engine kills what is still running after `grace_s`."""
    if proxy.status == "running":
        proxy.stop(timeout=grace_s)


def _lines(chunks: Iterable[bytes]) -> Iterator[bytes | None]:
    """The stream's lines whatever the chunks; `None` for one over `crossing.LINE_MAX`, dropped unread (at most twice it held)."""
    parts: list[bytes] = []
    size, over = 0, False
    for chunk in chunks:
        *whole, tail = chunk.split(b"\n")
        for piece in whole:
            line = None if over or size + len(piece) > crossing.LINE_MAX else b"".join((*parts, piece))
            parts, size, over = [], 0, False
            yield line
        if tail and not over:
            if size + len(tail) > crossing.LINE_MAX:
                parts, size, over = [], 0, True
            else:
                parts.append(tail)
                size += len(tail)
    if over:
        yield None
    elif parts:
        yield b"".join(parts)


def intact(chunks: Iterable[bytes]) -> bool:
    """Whether a log streamed from its start begins with smokescreen's first line: if not, rotation may have deleted unread lines."""
    head = b""
    try:
        for chunk in chunks:
            head += chunk
            if b"\n" in head or len(head) > crossing.LINE_MAX:
                break
    finally:
        getattr(chunks, "close", lambda: None)()
    return crossing.begins_the_log(head)


def _starting(room: str, chunks: Iterable[bytes], log: SqliteEgress, clock: Callable[[], float]) -> Iterator[bytes]:
    """The chunks of a log read whole, after `gap:log_rotated` if it does not begin as smokescreen's does (an empty one is a proxy that never wrote)."""
    lead: list[bytes] = []
    rest = iter(chunks)
    for chunk in rest:
        lead.append(chunk)
        if b"\n" in chunk or sum(map(len, lead)) > crossing.LINE_MAX:
            break
    if lead and not intact(lead):
        log.gap(room, int(clock() * 1000), "log_rotated")
    yield from lead
    yield from rest


def feed(room: str, chunks: Iterable[bytes], log: SqliteEgress, clock: Callable[[], float]) -> None:
    """Every handed line: crossings as rows; non-smokescreen lines counted (the room reads unwitnessed); over-long
    lines read if they parse but still unwitnessed; proxy talk dropped."""
    for line in _lines(chunks):
        if line is None or len(line) > crossing.LONG_LINE:
            log.gap(room, int(clock() * 1000), "unreadable")
        seen = Skipped.UNREADABLE if line is None else crossing.read(line) if line.strip() else Skipped.TALK
        if isinstance(seen, Decision | Close):
            log.crossed(room, seen)
        elif seen is Skipped.UNREADABLE:
            log.unreadable(room, int(clock() * 1000))


class Follower:
    """One live room's proxy log, on its own thread."""

    def __init__(self, room: str, stream: Iterable[bytes], log: SqliteEgress, clock: Callable[[], float], lost: Callable[[], None]) -> None:
        self._room, self._stream, self._log, self._clock, self._lost = room, stream, log, clock, lost
        self._thread = threading.Thread(target=self._run, name=f"egress-{room}", daemon=True)
        self._state = threading.Lock()
        self._asked, self._done = threading.Event(), threading.Event()
        self._armed = self._ended = False

    def start(self) -> None:
        self._thread.start()

    def arm(self) -> bool:
        """The room is up: from now the end of the stream, unasked, is a loss. False when it ended before (the proxy died at its start)."""
        with self._state:
            self._armed = True
            return not self._ended

    def expect_end(self) -> None:
        """The proxy is about to be stopped: the end of the stream is the stop's, not a loss."""
        self._asked.set()

    def join(self, timeout_s: float) -> bool:
        """Wait until the log is read to its end (not for the loss handling) and say whether it was."""
        return True if threading.current_thread() is self._thread else self._done.wait(timeout_s)

    def _run(self) -> None:
        try:
            feed(self._room, self._stream, self._log, self._clock)
            whole = True
        except Exception:  # noqa: BLE001  (a stream that broke, or a row that could not be kept: either way the log is no longer whole)
            whole = False
        asked = self._asked.is_set()
        if not (whole and asked):
            with contextlib.suppress(Exception):                 # the row that says so may be the thing that failed; the stop is the answer
                self._log.gap(self._room, int(self._clock() * 1000), "stream_ended" if whole else "stream_broke")
        with self._state:
            self._ended, loss = True, self._armed and not asked
        self._done.set()
        if loss:
            self._lost()


class Followers:
    """Each live room's follower and the proxy stop order; with no log, proxies stop gently and nothing is read.

    `failures` and `gone` are the engine client's exceptions."""

    def __init__(self, log: SqliteEgress | None, clock: Callable[[], float], lose: Callable[[str], object], failures: tuple[type[Exception], ...],
                 gone: type[Exception]) -> None:
        self._log, self._clock, self._lose, self._failures, self._gone = log, clock, lose, failures, gone
        self._live: dict[str, Follower] = {}
        self._removing: dict[str, list[Any]] = {}      # a room's lock, and how many hold it or wait for it
        self._guard = threading.Lock()

    def lost_to(self, handler: Callable[[str], object]) -> None:
        """Who stops a room whose proxy log was lost: its owner, who also closes its row and drops its session."""
        self._lose = handler

    @contextlib.contextmanager
    def exclusive(self, room: str) -> Iterator[None]:
        """One removal per room at a time; a waiter finds nothing left, so no log is read twice."""
        with self._guard:
            entry = self._removing.setdefault(room, [threading.Lock(), 0])
            entry[1] += 1
        try:
            with entry[0]:
                yield
        finally:
            with self._guard:
                entry[1] -= 1
                if not entry[1]:
                    del self._removing[room]

    def follow(self, room: str, open_stream: Callable[[], Iterable[bytes]]) -> None:
        """Start following before the room exists. `EngineError` when the stream cannot be opened: the room is not started unwitnessed."""
        if self._log is None:
            return
        try:
            stream = open_stream()
        except self._failures:
            raise EngineError("the room's proxy log could not be followed, so the room was not started") from None
        follower = Follower(room, stream, self._log, self._clock, lambda: self._lost_room(room))
        self._live[room] = follower
        follower.start()

    def arm(self, room: str) -> None:
        """Once the room is up. `EngineError` when its proxy's log ended while it was starting."""
        follower = self._live.get(room)
        if follower is not None and not follower.arm():
            raise EngineError("the room's proxy stopped while the room was starting")

    def drain(self, room: str, stop: Callable[[], None], logs: Callable[[], Iterable[bytes]]) -> None:
        """Stop the proxy (SIGTERM) and read its log to the end, from the follower or the engine's copy.

        A log not starting as smokescreen's is `gap:log_rotated`; an unclosed tunnel closes at the stop, bytes unknown."""
        follower = self._live.pop(room, None)
        if follower is not None:
            follower.expect_end()
        with contextlib.suppress(*self._failures):               # a proxy that will not stop is killed by the removal that follows
            stop()
        if (log := self._log) is None:
            return
        try:
            self._keep(log, room, follower, logs)
        except Exception as exc:  # noqa: BLE001  (a log that cannot be written must not stop a room being removed: its crossings are then unwitnessed, and said so)
            print(f"  rooms  the egress log of room {room} was not kept: {exc}", file=sys.stderr, flush=True)

    def _keep(self, log: SqliteEgress, room: str, follower: Follower | None, logs: Callable[[], Iterable[bytes]]) -> None:
        now = lambda: int(self._clock() * 1000)  # noqa: E731
        try:
            if follower is not None:
                if not follower.join(DRAIN_S):
                    log.gap(room, now(), "stream_behind")                      # what it had not read when the stop's wait ended is read by no one
                if not intact(logs()):
                    log.gap(room, now(), "log_rotated")
            else:
                feed(room, _starting(room, logs(), log, self._clock), log, self._clock)
        except self._gone:
            pass                                                              # removed under us: nothing left to read
        except self._failures:
            log.gap(room, now(), "log_unread")
        log.drained(room, now())

    def begins(self, find: Callable[[], Any]) -> bool:
        """Whether the proxy's log is intact: True with no proxy or no log kept, False when unknown."""
        if self._log is None:
            return True
        try:
            proxy = find()
            return proxy is None or intact(proxy.logs(stdout=False, stderr=True, stream=True, follow=False))
        except EngineError:
            return False
        except self._failures:
            return False

    def _lost_room(self, room: str) -> None:
        """What the room does from here is not seen: its owner stops it. The row of the gap is written."""
        try:
            self._lose(room)
        except Exception as exc:  # noqa: BLE001  (the sweep finds a room that is left; this is a thread of its own, with no one to raise to)
            print(f"  rooms  room {room} lost its egress log and could not be stopped: {exc}", file=sys.stderr, flush=True)
