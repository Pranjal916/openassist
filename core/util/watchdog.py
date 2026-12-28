"""A service that watches its own health from inside and exits when it stays unhealthy.

`restart: unless-stopped` ignores a live but wedged container, and a sidecar would need the Docker
socket. So each service checks itself every `EVERY_S`; after `FAILURES` in a row it SIGTERMs itself
(so shutdown writes land) and `os._exit(EXIT_CODE)` after `TERM_GRACE_S`. A check asks whether this
service answers, never its dependencies, and sets its own timeout.

The probe goes through the service's own listener, so a blocked loop or full pool trips it within one
to two minutes: no console work may hold its loop past a minute. The rooms broker answers `/healthz`
on its own threads. Only in a service container (`OPENASSIST_ROLE` set), where a restart policy stands.
"""

from __future__ import annotations

import http.client
import os
import signal
import sys
import threading
import time
from collections.abc import Callable
from typing import Any

from core import runtime
from core.util import hops

__all__ = ["EVERY_S", "EXIT_CODE", "FAILURES", "GRACE_S", "PROBE_TIMEOUT_S", "TERM_GRACE_S", "Watchdog", "hop_ok", "http_ok", "probe_host", "start", "terminate"]

#: Seconds between checks: three failures in a row are a minute, as long as compose's own check takes to call a service unhealthy.
EVERY_S = 20.0
FAILURES = 3
#: A service is given this long to come up (migrations, a first sweep) before the first check.
GRACE_S = 60.0
#: A probe's patience: well under `EVERY_S` times `FAILURES`, over the slowest honest answer.
PROBE_TIMEOUT_S = 10.0
#: EX_SOFTWARE: not 0 and not the 2 a refused start returns; what the hard exit returns when SIGTERM was not enough.
EXIT_CODE = 70
#: How long a process is given to shut down on SIGTERM (compose's `stop_grace_period` is 15 s) before it is exited hard.
TERM_GRACE_S = 10.0
#: How much of a failure's message is said.
SAID_CHARS = 200


def _say(line: str) -> None:
    print(line, file=sys.stderr, flush=True)


def terminate(code: int, *, kill: Callable[[int, int], Any] = os.kill, hard_exit: Callable[[int], Any] = os._exit, grace_s: float = TERM_GRACE_S) -> None:
    """Ends this process: SIGTERM to itself so uvicorn's shutdown runs, and `hard_exit(code)` after `grace_s` if that has not ended it. A process that is pid 1
    ignores a signal it has no handler for, and a wedged one may never get to its handler; the timer is a daemon so a clean shutdown is not held up by it."""
    hard = threading.Timer(grace_s, hard_exit, args=(code,))
    hard.daemon = True
    hard.start()
    kill(os.getpid(), signal.SIGTERM)


class Watchdog:
    def __init__(self, name: str, check: Callable[[], Any], *, failures: int = FAILURES, exit: Callable[[int], Any] = terminate,
                 say: Callable[[str], None] = _say) -> None:
        self._name, self._check, self._failures, self._exit, self._say = name, check, failures, exit, say
        self._failed = 0
        #: True once it has asked for the exit, which a real one never returns from.
        self.tripped = False

    def step(self) -> None:
        """One check. A pass clears the run of failures; the third failure in a row is the exit."""
        try:
            healthy, why = self._check() is not False, "the check said no"
        except Exception as exc:                                                   # noqa: BLE001
            healthy, why = False, f"{type(exc).__name__}: {exc}"[:SAID_CHARS]
        if healthy:
            self._failed = 0
            return
        self._failed += 1
        self._say(f"  {self._name}  health check failed ({self._failed} of {self._failures}): {why}")
        if self._failed >= self._failures:
            self._say(f"  {self._name}  unhealthy {self._failures} checks in a row: shutting down so the restart policy starts it again")
            self.tripped = True
            self._exit(EXIT_CODE)


def start(name: str, check: Callable[[], Any], *, every_s: float = EVERY_S, grace_s: float = GRACE_S, failures: int = FAILURES,
          exit: Callable[[int], Any] = terminate, say: Callable[[str], None] = _say) -> threading.Thread | None:
    """Runs `check` on a daemon thread, after `grace_s`, every `every_s`. None unless this is a service container, where compose restarts what exits."""
    if not (runtime.in_container() and os.environ.get(runtime.ROLE_ENV)):
        return None
    dog = Watchdog(name, check, failures=failures, exit=exit, say=say)

    def loop() -> None:
        time.sleep(grace_s)
        while not dog.tripped:
            dog.step()
            if not dog.tripped:
                time.sleep(every_s)

    thread = threading.Thread(target=loop, name=f"watchdog-{name}", daemon=True)
    thread.start()
    return thread


def probe_host(bind: str) -> str:
    """Where a service that listens on `bind` is asked: loopback for a wildcard, the address itself otherwise."""
    return "127.0.0.1" if bind in ("0.0.0.0", "::", "") else bind


def _answers(connection: http.client.HTTPConnection, path: str) -> None:
    try:
        connection.request("GET", path)
        status = connection.getresponse().status
    finally:
        connection.close()
    if status != 200:
        raise RuntimeError(f"{path} answered {status}")


def http_ok(host: str, port: int, path: str, *, timeout: float = PROBE_TIMEOUT_S) -> Callable[[], None]:
    """A check that `path` answers 200 on the service's own port. Asked of the socket itself: no proxy variable is read."""
    return lambda: _answers(http.client.HTTPConnection(host, port, timeout=timeout), path)


def hop_ok(callee: str, path: str, *, timeout: float = PROBE_TIMEOUT_S) -> Callable[[], None]:
    """A check that `path` answers 200 on the service's own hop socket (`core.util.hops`), as its own uid, as its container check does."""
    return lambda: _answers(hops.HopConnection(callee, timeout=timeout), path)
