"""The per-attempt cap and the endpoint strikes of the chain's silent phase.

`OPENASSIST_CHAIN_ATTEMPT_S` caps one member's seconds; `OPENASSIST_CHAIN_STRIKES` is how many slow members
mark an endpoint down for the turn. Each is clamped; a bad value raises `ChainConfigError`."""

from __future__ import annotations

import logging
import math
import os
import re

from core import runtime as runtime_mod
from core.security import rails

__all__ = ["ATTEMPT_ENV", "BOUND_KEY", "ChainConfigError", "STRIKES_BOUND_KEY", "STRIKES_ENV", "attempt_s",
           "deadline", "Down", "ENDPOINT_DOWN", "POOL_SENTENCE", "pool_exhausted_line", "strikes", "validate"]

ATTEMPT_ENV = "OPENASSIST_CHAIN_ATTEMPT_S"
#: The bare key names; both live under the `agent` object of the policy file.
BOUND_KEY = "max_chain_attempt_seconds"
STRIKES_ENV = "OPENASSIST_CHAIN_STRIKES"
STRIKES_BOUND_KEY = "max_chain_strikes"
#: Slow or timed-out members on one endpoint that mark it down for the turn, unless set.
DEFAULT_STRIKES = 2
#: The default cap is this share of the pool: without one, a single hung provider spends all of it.
POOL_SHARE = 3


class ChainConfigError(ValueError):
    """The per-attempt setting or its policy bound is unusable; the message names the key."""


_log = logging.getLogger(__name__)


def attempt_s(*, strict: bool = True) -> float:
    """Seconds one member may be asked, read on every call. `strict=False` (the call-time
    reader) answers the default with a log line when the setting or its bound has gone bad."""
    try:
        return _attempt_s()
    except ChainConfigError as exc:
        if strict:
            raise
        _log.warning("chain attempt cap unusable, using the default: %s", exc)
        return runtime_mod.chain_pool_s() / POOL_SHARE


def _attempt_s() -> float:
    try:
        bound = rails.agent_optional_positive_int(BOUND_KEY)
    except rails.PolicyKeyError as exc:
        raise ChainConfigError(str(exc)) from exc
    raw = os.environ.get(ATTEMPT_ENV)
    if raw is None or raw == "":
        value = runtime_mod.chain_pool_s() / POOL_SHARE
    else:
        try:
            value = float(raw)
        except ValueError:
            value = 0.0
        if not (math.isfinite(value) and value > 0):
            raise ChainConfigError(f"{ATTEMPT_ENV}={raw!r} must be a positive number of seconds")
    return min(value, float(bound)) if bound else value


def strikes(*, strict: bool = True) -> int:
    """Slow members on one endpoint that mark it down for the turn, read on every call.
    `strict=False` answers the default with a log line when the setting or its bound is bad."""
    try:
        return _strikes()
    except ChainConfigError as exc:
        if strict:
            raise
        _log.warning("chain strike count unusable, using the default: %s", exc)
        return DEFAULT_STRIKES


def _strikes() -> int:
    try:
        bound = rails.agent_optional_positive_int(STRIKES_BOUND_KEY)
    except rails.PolicyKeyError as exc:
        raise ChainConfigError(str(exc)) from exc
    raw = os.environ.get(STRIKES_ENV)
    if raw is None or raw == "":
        value = DEFAULT_STRIKES
    else:
        try:
            value = int(raw)
        except ValueError:
            value = 0
        if value <= 0:
            raise ChainConfigError(f"{STRIKES_ENV}={raw!r} must be a positive whole number")
    return min(value, bound) if bound else value


#: Said on the `model_skip` row of a member passed over because its endpoint failed earlier.
ENDPOINT_DOWN = "its endpoint failed earlier in this turn"
#: The reason (`chain.classify`) that marks an endpoint down at once: no HTTP reply at all (refused, DNS,
#: TLS).
_TRANSPORT = frozenset({"unreachable"})
#: Reasons that count a strike: the endpoint took the connection and then said nothing in time.
_SLOW = frozenset({"slow", "timed out"})
#: A router's 5xx (`failing (502)`, `dead (503)`) strikes too; it defers the endpoint's members rather than
#: dropping them.
_FIVE_XX = re.compile(r"^(failing|dead) \(5\d\d\)$")


class Down:
    """Endpoints that failed during one turn (outlives each `chat()` call), so members behind a dead or silent
    router are passed over. A refused connection marks at once; `strikes()` slow members mark; slow 5xx only
    strike."""

    def __init__(self) -> None:
        self._down: set[str] = set()
        self._struck: dict[str, int] = {}
        self._deferred: set[str] = set()

    @staticmethod
    def _key(member, client) -> str:
        """The client's endpoint, or "" for one that names none (nothing is tracked then)."""
        return str(getattr(client, "base_url", None) or "")

    def note(self, member, client, reason: str) -> None:
        key = self._key(member, client)
        if not key:
            return
        if reason in _TRANSPORT:
            self._down.add(key)
        elif reason in _SLOW:
            self._struck[key] = self._struck.get(key, 0) + 1
            if self._struck[key] >= strikes(strict=False):
                self._down.add(key)
        elif _FIVE_XX.match(reason):
            self._struck[key] = self._struck.get(key, 0) + 1

    def begin_call(self) -> "Down":
        """A new `chat()` call: strikes and marks stand, a held-back member may be held again."""
        self._deferred.clear()
        return self

    def holds(self, member, client) -> bool:
        return bool(self._key(member, client)) and self._key(member, client) in self._down

    def defer(self, members, position: int, pool_left: float, floor_s: float) -> bool:
        """Move `members[position]` to the end once and return True when its endpoint has its strikes (or one,
        and asking it could leave the pool under one attempt's share) and a later member on another endpoint
        could use it."""
        member, client, _refusal = members[position]
        key = self._key(member, client)
        struck = self._struck.get(key, 0)
        if not struck or member.name in self._deferred:
            return False
        share = attempt_s(strict=False)
        if (struck < strikes(strict=False) and
                pool_left - min(share, pool_left) >= share - floor_s):
            return False
        if not any(c is not None and self._key(m, c) != key and not self.holds(m, c)
                   for m, c, _r in members[position + 1:]):
            return False
        self._deferred.add(member.name)
        members.append(members[position])
        return True


def deadline(fallback: bool, head: bool, first_s: float, pool_left: float, *, alone: bool = False) -> float:
    """The first-token deadline for one member: a pick, or a member with nobody behind it (`alone`), gets the
    ordinary deadline; a fallback member is capped at `attempt_s()` (the first at `first_s`) and the pool."""
    if not fallback:
        return min(first_s, pool_left) if head else pool_left
    cap = float("inf") if alone and head else attempt_s(strict=False)
    return min(first_s if head else float("inf"), cap, pool_left)


def validate() -> None:
    attempt_s()
    strikes()


#: What the conversation says when the pool ran out; `pool_exhausted_line` is the account behind it.
POOL_SENTENCE = "No model answered in time. Try again in a moment."


def pool_exhausted_line(*, pool_left: float, floor_s: float) -> str:
    """The line a turn ends on when the chain's shared time budget ran out before every member had a turn."""
    return (f"no model in the chain answered — the chain's time budget ran out with "
            f"{max(pool_left, 0.0):.0f}s left, under the {floor_s:.0f}s floor to try another")
