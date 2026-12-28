"""How many client-error reports one reporter may send, and how many the table keeps
(`security.client_errors_*`). Pruned on the insert that could overshoot (`core.obs.api_store`), not by a daily job: a
render loop would pass the bound for a day. The window count is per process, so a restart forgets
it.
"""

from __future__ import annotations

import threading
from collections import deque
from dataclasses import dataclass

from fastapi import HTTPException, Request

from core.api.v1._base import api_token, client_of, proved_session, supplied_token, tokens_match
from core.security import rails
from core.util.fingerprint import sha256_hex

__all__ = ["KEYS", "Limits", "Window", "limits", "window_of", "reporter", "admit"]

KEYS = ("client_errors_per_window_max", "client_errors_window_secs",
        "client_errors_rows_max", "client_errors_days_max")


@dataclass(frozen=True)
class Limits:
    per_window: int
    window_ms: int
    rows_max: int
    days_max: int


def limits() -> Limits:
    """The four numbers of the policy in force, read off one copy of it, or `PolicyKeyError`
    naming the first bad key."""
    per_window, window_secs, rows_max, days_max = rails.security_required_positive_ints(*KEYS)
    return Limits(per_window, window_secs * 1000, rows_max, days_max)


limits()        # a missing or invalid key stops the start


class Window:
    """A rolling count of hits per key. Not persistent, and safe across the server's threads."""

    def __init__(self) -> None:
        self._hits: dict[str, deque[int]] = {}
        self._lock = threading.Lock()

    def __len__(self) -> int:
        """How many keys are held. Every `admit` drops the ones with no hit left in the window,
        so this is bounded by the reporters active in one window, not by every one ever seen."""
        with self._lock:
            return len(self._hits)

    def admit(self, key: str, *, now: int, cap: int, window_ms: int) -> int:
        """0, with the hit counted, while `key` has fewer than `cap` hits inside the window;
        else the milliseconds until its oldest hit leaves it, with nothing counted."""
        with self._lock:
            for idle in [k for k, hits in self._hits.items() if not _trim(hits, now, window_ms)]:
                del self._hits[idle]
            hits = self._hits.setdefault(key, deque())
            if len(hits) >= cap:
                return hits[0] + window_ms - now
            hits.append(now)
            return 0


def _trim(hits: deque[int], now: int, window_ms: int) -> bool:
    """Drop the hits that have left the window, and any stamped ahead of `now` (the clock stepped
    back; they would count until it caught up). True while any are left."""
    while hits and not 0 <= now - hits[0] < window_ms:
        hits.popleft()
    return bool(hits)


_MAKING = threading.Lock()


def window_of(app) -> Window:
    """This app's one `Window`, made on the first report."""
    held = getattr(app.state, "client_error_window", None)
    if held is None:
        with _MAKING:
            held = getattr(app.state, "client_error_window", None)
            if held is None:
                held = app.state.client_error_window = Window()
    return held


def reporter(request: Request) -> tuple[str, str]:
    """THE CREDENTIAL THAT PROVED THE REQUEST DECIDES, as in `require_token`: a bearer caller counts
    by address, a session by its verified cookie's id, so a made-up cookie buys no fresh count."""
    if not tokens_match(supplied_token(request), api_token()):
        sid = proved_session(request)
        if sid:
            return "session:" + sha256_hex(sid)[:16], "session"
    return "address:" + client_of(request), "client address"


def admit(request: Request, *, now: int, lim: Limits) -> None:
    """Count this report against its reporter, or refuse it with the house 429 and a wait."""
    key, who = reporter(request)
    wait_ms = window_of(request.app).admit(key, now=now, cap=lim.per_window,
                                           window_ms=lim.window_ms)
    if not wait_ms:
        return
    secs = -(-wait_ms // 1000)
    raise HTTPException(status_code=429, headers={"Retry-After": str(secs)}, detail={
        "error": "rate_limited",
        "detail": (f"this {who} has sent {lim.per_window} client-error reports in the last "
                   f"{lim.window_ms // 1000} seconds; this one was not stored."),
        "hint": (f"Try again in {secs} seconds. A page that keeps throwing the same error has "
                 f"one bug to report, not {lim.per_window} a minute."),
    })

