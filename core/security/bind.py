"""Which address a process may bind: invariant 3, as code rather than a sentence.

A leaf, deliberately: the standard library and `core.runtime` only, so `core.api` and
`core.cell.app` can both ask the same question without reaching into each other's half of
the door. `hostd/server.py` holds the same pair of host sets for its own bind check — a
third copy, not a shared import, because `core` must not import from `hostd`.
"""

from __future__ import annotations

import ipaddress
import logging
import os
import socket
import struct
from pathlib import Path

from core.runtime import in_container

__all__ = ["NonLoopbackBind", "LOOPBACK_HOSTS", "WILDCARD_HOSTS", "resolve_bind", "reached_off_box"]

_log = logging.getLogger(__name__)

#: The container's routes: its own networks and their gateways.
_ROUTE_TABLE = Path("/proc/net/route")


class NonLoopbackBind(RuntimeError):
    """This port can start runs, so it is not allowed onto the LAN by accident."""


LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1", "[::1]"})

#: Addresses that mean "every interface". Refused whatever the escape hatch says — see
#: `resolve_bind`, and `hostd/server.py`, which holds the same pair of names.
WILDCARD_HOSTS = frozenset({"0.0.0.0", "::", "[::]", "*", ""})


def resolve_bind(host: str | None = None) -> str:
    """The bind address, refusing anything that is not loopback.

    This process starts runs and decides approvals, so it follows the rule `hostd` and the gateway do.
    The escape hatch (`OPENASSIST_ALLOW_REMOTE_UI=1`) needs the words typed and covers a named interface
    (Tailscale is the intended path; never 0.0.0.0 or Funnel), never a wildcard on a host. In a container a
    wildcard binds only the namespace the compose file attached, so it is allowed with the container marker
    and the waiver both, as the Go side requires (`gateway/cmd/gateway/main.go:checkBindAddr`);
    `core.runtime.in_container` is the shared predicate (`tests/api/test_bind_and_suite_boundaries.py`).
    """
    resolved = host or os.environ.get("OPENASSIST_BIND_ADDR") or "127.0.0.1"
    if resolved in LOOPBACK_HOSTS:
        return resolved
    if resolved.strip() in WILDCARD_HOSTS:
        if in_container() and os.environ.get("OPENASSIST_ALLOW_REMOTE_UI") == "1":
            return resolved
        raise NonLoopbackBind(
            f"refusing to bind mission control to {resolved!r}, and OPENASSIST_ALLOW_REMOTE_UI "
            f"does not widen this one on a host. A wildcard binds every interface this "
            f"machine has, and this port can start runs that spend on your plan and can "
            f"decide approvals. Name the interface you mean: bind 127.0.0.1, or a Tailscale "
            f"address, which is private by construction. Inside a container a wildcard is "
            f"scoped by the network namespace and is permitted with the waiver set."
        )
    if os.environ.get("OPENASSIST_ALLOW_REMOTE_UI") == "1":
        return resolved
    raise NonLoopbackBind(
        f"refusing to bind mission control to {resolved!r}. This port can start runs that "
        f"spend on your plan and can decide approvals (the credential boundary). Bind 127.0.0.1, "
        f"or a Tailscale address with OPENASSIST_ALLOW_REMOTE_UI=1 if you mean it."
    )


def reached_off_box(state: object, host: str, peer: str) -> bool:
    """Has this process been reached other than by loopback? Latched on `state.reached_off_box` the first time a request names a non-loopback Host,
    comes (on the host) from a non-loopback peer, or comes (in a container) from an IPv4 peer on none of its networks: the published bind the
    environment names is then stale, and a later request naming loopback is the requester's own word. `account.private_link` reads it, so
    `approvals.reauth: auto` asks. Each branch only ever adds a latch."""
    if getattr(state, "reached_off_box", None):
        return True
    # THE STACK'S OWN NAME FOR THE CONSOLE (`OPENASSIST_ROOM_FACING_HOSTS`, `account.room_facing_hosts`) is how the agent calls it: no proof of
    # an off-box reach when the peer is on the compose network and is not its gateway (the road a published-port request takes), or is a unix
    # socket's caller, which the hop gate names by service (`core.util.hops.gated`) where a TCP peer is always an address.
    stack = ({name.strip().lower() for name in os.environ.get("OPENASSIST_ROOM_FACING_HOSTS", "").split(",")}
             if in_container() and (_on_the_stack_network(peer) or _named_by_the_hop_gate(peer)) else set())
    why = (f"a request named Host {host!r}" if host.lower() not in LOOPBACK_HOSTS | stack
           else f"a request came from {peer!r}" if peer not in LOOPBACK_HOSTS and not in_container()
           else f"a request came from {peer!r}, on none of this container's networks" if in_container() and _off_every_network(peer) else "")
    if why:
        state.reached_off_box = why
        _log.warning("this console is reachable off this machine (%s): the link is not private from now on, so a card asks for the password", why)
    return bool(why)


def _named_by_the_hop_gate(peer: str) -> bool:
    """Is `peer` a name, not an address: a caller on this machine's unix socket?"""
    try:
        ipaddress.ip_address(peer)
    except ValueError:
        return bool(peer)
    return False


def _on_the_stack_network(peer: str) -> bool:
    """Is `peer` on a network this container sits on, and none of its gateways? False when the route table cannot be read."""
    found = _routes(peer)
    return found is not None and found[0] not in found[1] and any(found[0] in net for net in found[2])


def _off_every_network(peer: str) -> bool:
    """Is `peer` an IPv4 address, not loopback, on no network this container sits on? On Linux a published port keeps the client's own
    address (Docker Desktop shows the gateway instead). False whenever the peer cannot be placed: no table, no networks in it, IPv6."""
    found = _routes(peer)
    return (found is not None and found[0].version == 4 and not found[0].is_loopback and bool(found[2])
            and not any(found[0] in net for net in found[2]))


def _routes(peer: str) -> tuple[ipaddress.IPv4Address | ipaddress.IPv6Address, set, list] | None:
    """`(peer, gateways, networks)` from the container's route table; None when the peer is no address or the table cannot be read."""
    try:
        address = ipaddress.ip_address(peer)
        rows = [line.split() for line in _ROUTE_TABLE.read_text(encoding="ascii").splitlines()[1:]]
        hops = [(_ip(row[1]), _ip(row[2]), _ip(row[7])) for row in rows if len(row) > 7]
    except (OSError, ValueError, struct.error):
        return None
    gateways = {ipaddress.ip_address(gateway) for _, gateway, _ in hops if gateway != "0.0.0.0"}
    return address, gateways, [ipaddress.ip_network(f"{dest}/{mask}") for dest, gateway, mask in hops if gateway == "0.0.0.0" and dest != "0.0.0.0"]


def _ip(hexed: str) -> str:
    """`/proc/net/route`'s little-endian hex as a dotted address."""
    return socket.inet_ntoa(struct.pack("<L", int(hexed, 16)))
