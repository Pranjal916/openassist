"""What a room may reach, in the terms of the smokescreen that stands in front of it.

A room's `hosts` are exact lowercase hostnames. Smokescreen's ACL matches the name in a request and holds no
port, so a host here carries none: a `host:port` that the proxy could not enforce would be a wall in the audit
row and not on the network. Smokescreen refuses a name that resolves to a private address whatever the ACL says,
which a name cannot be checked for here; what policy refuses is an address or a name that is private by
convention. A `lan` entry (`lan.py`) is the one exception, and it is this room's alone: its exact host is listed beside the hosts and the one address
and port it is pinned to are allowed in this room's proxy config, so no other room, the sentinel or the edge reaches it. The files are JSON, which is YAML,
so the renderer needs no YAML library and quotes nothing.
"""

from __future__ import annotations

import ipaddress
import json
import re
from collections.abc import Iterable
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.workload.lan import Lan

__all__ = ["ACL_PATH", "CONFIG_PATH", "LABEL", "MAX_HOSTS", "NUMBER", "PRIVATE_TLDS", "PROXY_PORT", "PROXY_VARIABLES", "acl", "config", "problem", "proxy_env", "proxy_owned"]

PROXY_PORT = 4750
CONFIG_PATH = "/etc/smokescreen/smokescreen.yaml"
ACL_PATH = "/etc/smokescreen/acl.yaml"
MAX_HOSTS = 64
LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
#: A last label a URL parser (WHATWG, as Node's) reads as a number, and so the host as an IPv4 address: digits (a single integer, a short form, an
#: octal), or `0x` and hex digits. `0xa9.0xfe.0xa9.0xfe` is 169.254.169.254 to it, and to the proxy's ACL only a name.
NUMBER = re.compile(r"[0-9]+|0x[0-9a-f]*")
#: Final labels a public resolver does not answer for: this machine, its network, reverse lookups.
PRIVATE_TLDS = ("localhost", "local", "internal", "lan", "localdomain", "arpa")
#: Reached directly, never through the proxy: the room's own loopback.
_NO_PROXY = "localhost,127.0.0.1,::1"


def problem(host: str, *, names: bool = True) -> tuple[str, str] | None:
    """(refusal code, message) for the first rule `host` breaks, None for a name the ACL can list. `names=False` leaves out the rule on a name only
    this network answers (one label, or a last label no public resolver answers for): a LAN entry's exact host is held to the rest (`lan.py`)."""
    shown = repr(host[:80])
    try:
        address = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        address = None
    if address is not None:
        if address.is_global:
            return "host_syntax", f"host {shown} is an address; a host is a name"
        return "private_host", f"host {shown} is a private, loopback or link-local address"
    labels = host.split(".")
    if len(host) > 253 or not all(LABEL.fullmatch(label) for label in labels):
        return "host_syntax", (f"host {shown} is not an exact lowercase hostname: no wildcard, path or port "
                               f"(the proxy's ACL lists hosts and cannot hold a port)")
    if names and (len(labels) == 1 or labels[-1] in PRIVATE_TLDS):
        return "private_host", f"host {shown} is a name only this machine or its network answers"
    if not any(c.isalpha() for c in labels[-1]) or NUMBER.fullmatch(labels[-1]):
        return "host_syntax", f"host {shown} ends in a number (decimal, octal or hex), which a resolver or a URL parser reads as an address"
    return None


def acl(hosts: Iterable[str], lan: Iterable[Lan] = ()) -> str:
    """The room's smokescreen ACL, in the shape of `config/smokescreen/hostd.acl.yaml`: the one rule is the
    default (the proxy gets no client certificate to name a caller by) and it enforces. The exact host of each `lan` entry is listed beside the
    hosts, and the address it may resolve to is `config`'s."""
    default = {"project": "room", "action": "enforce", "allowed_domains": sorted({*hosts, *(entry.host for entry in lan)})}
    return json.dumps({"version": "v1", "services": [], "default": default}, indent=2) + "\n"


def config(lan: Iterable[Lan] = ()) -> str:
    """`config/smokescreen/smokescreen.yaml` as the broker writes it: a held test compares the two. A room with `lan` entries has smokescreen's own
    `allow_addresses` for each, one address and one port, which lets that connection past its refusal of a private address and nothing else: the
    same room's proxy refuses every other private address and every other port of this one. No other room's proxy and neither the sentinel's nor the
    edge's is given it."""
    pinned = [entry.proxy_address for entry in lan]
    return json.dumps({"ip": "0.0.0.0", "port": PROXY_PORT, "allow_missing_role": True, "connect_timeout": "10s",
                       **({"allow_addresses": pinned} if pinned else {})}, indent=2) + "\n"


def proxy_env(proxy_host: str) -> dict[str, str]:
    """Both spellings of each variable: curl reads only the lowercase `http_proxy`, Go and Python either."""
    url = f"http://{proxy_host}:{PROXY_PORT}"
    pairs = {"HTTPS_PROXY": url, "HTTP_PROXY": url, "NO_PROXY": _NO_PROXY}
    return {**pairs, **{name.lower(): value for name, value in pairs.items()}}


#: The variables `proxy_env` sets, which a room's proxy settings own: a secret that would arrive as one is refused (`spec.py`).
PROXY_VARIABLES = frozenset(proxy_env(""))


def proxy_owned(name: str) -> bool:
    """Whether `name` is one of the room's proxy settings, in either case: a variable a plugin sets for itself must not be one."""
    return name.upper() in {variable.upper() for variable in PROXY_VARIABLES}
