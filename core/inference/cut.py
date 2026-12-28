"""A Stop cuts a model call that is waiting on the wire.

The loop is one thread, so a silent model blocks it in a read. The run's watcher (`core/runs/stopwatch`)
calls `cut(trace)`: each connection of the answer call is `shutdown(SHUT_RDWR)` (a cross-thread `close()`
does not wake the read) and `sdk.call` returns it as stopped. Only the loop's own answer is registered
(`metered.stoppable_trace`), since a cut summary would be stored. A call after the cut is shut on connect.
"""

from __future__ import annotations

import contextlib
import logging
import socket
import threading
from collections.abc import Iterator

__all__ = ["Flight", "watched", "cut"]

_log = logging.getLogger(__name__)

#: The events httpcore reports a new connection on; `return_value` is its network stream.
_CONNECTED = ("connection.connect_tcp.complete", "connection.connect_unix_socket.complete")


class Flight:
    """One model call's open connections, which a stop shuts down."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._streams: list = []
        #: Set by the first `cut`, and for good: the call is over, as far as the owner is concerned, and a connection it opens next is shut as it opens.
        self.stopped = False

    def hook(self, request) -> None:
        """An httpx `request` event hook: have httpcore name each connection this request opens to `_opened`. `trace` is the one key the cut reaches a socket by: a request that names its own (an SDK that
        traces its calls) keeps it, and the warning says why a Stop will not cut this call, since the owner would otherwise wait out the model with nothing said."""
        named = request.extensions.setdefault("trace", self._opened)
        if named != self._opened:
            _log.warning("a request names its own `trace` extension, so a Stop cannot cut this call: its connections are not in the flight")

    def _opened(self, event: str, info: dict) -> None:
        """Never raises: an exception here would fail a request that nobody stopped."""
        if event not in _CONNECTED:
            return
        try:
            with self._lock:
                self._streams.append(info.get("return_value"))
                stopped = self.stopped
            if stopped:
                self._shut()
        except Exception as exc:                                              # noqa: BLE001
            _log.warning("naming a model call's connection failed: %s: %s", type(exc).__name__, exc)

    def cut(self) -> bool:
        """Shut down every connection of this call. True the first time, and False on each repeat, so a count of what a stop took does not grow with the watcher's polls."""
        with self._lock:
            first, self.stopped = not self.stopped, True
        self._shut()
        return first

    def _shut(self) -> None:
        with self._lock:
            streams, self._streams = self._streams, []
        for stream in streams:
            try:
                stream.get_extra_info("socket").shutdown(socket.SHUT_RDWR)
            except (AttributeError, OSError):
                continue                                                      # already closed, or not a socket: nothing is left to wake


_LOCK = threading.Lock()
#: The calls in flight by the run they belong to.
_FLIGHTS: dict[str, list[Flight]] = {}


@contextlib.contextmanager
def watched(trace: str) -> Iterator[Flight]:
    """Register one call of `trace` for the span of the block."""
    flight = Flight()
    with _LOCK:
        _FLIGHTS.setdefault(trace, []).append(flight)
    try:
        yield flight
    finally:
        with _LOCK:
            calls = _FLIGHTS.get(trace, [])
            if flight in calls:
                calls.remove(flight)
            if not calls:
                _FLIGHTS.pop(trace, None)


def cut(trace: str) -> int:
    """How many calls of this run were cut by this call: what a stop takes, safe to repeat."""
    with _LOCK:
        flying = list(_FLIGHTS.get(trace, ()))
    return sum(flight.cut() for flight in flying)
