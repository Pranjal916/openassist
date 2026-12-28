"""A local model that is not resident is LOADING, and one answering another chat is BUSY; the turn says so.

A cold or busy local head gets `runtime.load_first_token_s()` as its first-token deadline and a `waiting`
frame. A model off this machine is never announced. `loading()` lets the critic spare the GPU."""

from __future__ import annotations

import math
import threading
import time

from core import runtime as runtime_mod
from core.config.wire import FIRST_WORD_WAIT_CEILING_S

_LOCK = threading.Lock()
#: member name -> monotonic time it last answered.
_WARM: dict[str, float] = {}
#: member name -> monotonic time its load deadline passes.
_LOADING: dict[str, float] = {}
#: member name -> monotonic start of each ask in flight on this machine. Entries older than the load deadline
#: are not counted, so a missed `settle` cannot make a model busy for good.
_ASKING: dict[str, list[float]] = {}


def is_cold(member, client, *, now: float | None = None) -> bool:
    if not getattr(client, "on_machine", False):
        return False
    now = time.monotonic() if now is None else now
    with _LOCK:
        seen = _WARM.get(member.name)
    return seen is None or now - seen > runtime_mod.warm_for_s()


def is_busy(member, client, *, now: float | None = None) -> bool:
    """Another ask for this local model is in flight: this one waits behind it."""
    if not getattr(client, "on_machine", False):
        return False
    now = time.monotonic() if now is None else now
    with _LOCK:
        return any(now - began < runtime_mod.load_first_token_s() for began in _ASKING.get(member.name, ()))


def first_token(member, client, on_wait, first_s: float, *, head: bool, reading_s: float = 0.0) -> float:
    """The first-token deadline for this ask: `first_s`, or the load deadline for a cold or busy `head`.

    Any cold or busy local model is announced via `on_wait(model, seconds, until_ms, reason)`, reason
    starting with its name (`chatframes.ts`). A warm one with a long prompt read is announced as reading."""
    if not getattr(client, "on_machine", False):
        return first_s
    now = time.monotonic()
    cold, busy = is_cold(member, client, now=now), is_busy(member, client, now=now)
    with _LOCK:
        _ASKING.setdefault(member.name, []).append(now)
    if not (cold or busy):
        if on_wait is not None and reading_s > 0 and first_s + reading_s > runtime_mod.stream_idle_s():
            longest = min(first_s + reading_s, FIRST_WORD_WAIT_CEILING_S)
            on_wait(member.model, round(longest, 1), int(time.time() * 1000 + longest * 1000),
                    f"{member.model} is reading a long request on this machine — its first word can take up to {math.ceil(longest / 60)} min")
        return first_s
    wait_s = max(runtime_mod.load_first_token_s(), first_s) if head else first_s
    if cold:
        with _LOCK:
            _LOADING[member.name] = now + wait_s
    if on_wait is not None:
        on_wait(member.model, round(wait_s, 1), int(time.time() * 1000 + wait_s * 1000),
                f"{member.model} is loading — the first answer can take a minute or two" if cold
                else f"{member.model} is answering another chat first")
    return wait_s


def settle(member, *, answered: bool, resident: bool = False) -> None:
    """The ask ended: the load is over, it no longer holds the model, and an answer means the model is resident. So does `resident`: an ask that was given its whole
    first-word wait and said nothing (a stall) had the model reading, so the next ask is no load and is never announced as one."""
    with _LOCK:
        _LOADING.pop(member.name, None)
        asking = _ASKING.get(member.name)
        if asking:
            asking.pop(0)
        if not asking:
            _ASKING.pop(member.name, None)
        if answered or resident:
            _WARM[member.name] = time.monotonic()


def loading(*, now: float | None = None) -> bool:
    now = time.monotonic() if now is None else now
    with _LOCK:
        return any(until > now for until in _LOADING.values())


def wait_resident(wall_s: float, *, step_s: float = 0.25) -> bool:
    """Wait up to `wall_s` for every load in flight to finish; True when none is left."""
    end = time.monotonic() + wall_s
    while loading():
        if time.monotonic() >= end:
            return False
        time.sleep(step_s)
    return True
