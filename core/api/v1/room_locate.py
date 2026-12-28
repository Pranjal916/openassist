"""Where the agent is on the console's network, resolved by name and cached briefly."""

from __future__ import annotations

import os
import socket
import time

from core.util import hops

__all__ = ["ROOM_HOSTS_ENV", "ROOM_ADDRESS_TTL_S", "room_addresses",
           "room_has_no_route", "forget_the_rooms_addresses", "ROOM_ROUTE_ENV"]

#: The service names the agent IS. Together with `ROOM_FACING_HOSTS_ENV` this is the whole of
#: the rule, and this is the half that binds when the console shares a network with the agent.
ROOM_HOSTS_ENV = "OPENASSIST_ROOM_HOSTS"

#: The deployment's own statement that the agent has NO network route to this door. Compose sets
#: it to `none` on the console only, and `tests/deploy/test_network_reach.py` holds it against the
#: networks. Without it, a name that does not resolve proves nothing: the agent may simply not be up
#: yet on a network it shares with the console.
ROOM_ROUTE_ENV = "OPENASSIST_ROOM_ROUTE"

#: How long the agent's resolved ADDRESSES are trusted. Short, because a container that restarts
#: can come back on a different address. A module constant like the sibling lockout windows in
#: `account.py`; no operator lever. Absence (NXDOMAIN) is never cached.
ROOM_ADDRESS_TTL_S = 30.0

_CACHE: tuple[float, frozenset[str]] | None = None


def room_has_no_route() -> bool:
    """The deployment states the agent has no TCP route here: hops are on AND `ROOM_ROUTE_ENV` is
    `none`. Nothing is looked up then: the statement, the network wall over every stack
    (`tests/deploy/test_network_reach.py`) and the journey's address-dialling wall are the proof,
    and a lookup that leaves the machine only adds a slow, failing resolver to every sign-in."""
    return bool(hops.hop_dir()) and os.environ.get(ROOM_ROUTE_ENV) == "none"


def room_addresses() -> frozenset[str]:
    """Every address the names in `ROOM_HOSTS_ENV` resolve to, cached briefly when found. EMPTY WHEN
    NOTHING RESOLVES (a fail-open `account.refuse_while_the_room_cannot_be_located` closes), and an
    empty answer is never cached, so a room that starts later is seen at the next sign-in."""
    global _CACHE
    if room_has_no_route():
        return frozenset()
    now = time.monotonic()
    if _CACHE is not None and now - _CACHE[0] < ROOM_ADDRESS_TTL_S:
        return _CACHE[1]
    # Resolved, not configured: compose hands out container addresses and nothing writes them into a
    # file.
    found: set[str] = set()
    for entry in (e.strip() for e in os.environ.get(ROOM_HOSTS_ENV, "").split(",")):
        if not entry:
            continue
        try:
            for info in socket.getaddrinfo(entry, None, proto=socket.IPPROTO_TCP):
                found.add(str(info[4][0]))
        except OSError:
            continue
    if found:
        _CACHE = (now, frozenset(found))
    return frozenset(found)


def forget_the_rooms_addresses() -> None:
    """Drop the cached addresses. For a test that has just changed what the names resolve to."""
    global _CACHE
    _CACHE = None
