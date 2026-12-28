"""What a room is given when the plugin brought no `permissions.json`.

Hosts: the catalog's `allowHosts`, else `known-hosts.json`, else none. Secrets: `isSecret`, catalog-listed, or
names ending TOKEN, KEY, SECRET or PASSWORD, each a typed token. Scopes unknown; unlabelled tools are writes.
Every filled field is marked (`Inference.marks`) and floors the plugin at `high`. Decides no tier.
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass

from core.plugins.domain.canonical import SpecError
from core.plugins.domain.fields import exact, text, texts
from core.workload.spec import NAME, SECRET_NAME
from core.plugins.domain.launch import variable
from core.plugins.domain.secret import Secret, SecretKind
from core.plugins.domain.workload_spec import HOST
from core.workload import egress

__all__ = ["MARKS", "Described", "Inference", "KnownHosts", "Service", "Variable", "infer"]

#: The fields inference fills in for a plugin with no block, which is every field the card marks and the floor reads.
MARKS = ("directions", "hosts", "scopes", "secrets")
_NAMED_LIKE_A_SECRET = re.compile(r".*(TOKEN|KEY|SECRET|PASSWORD)", re.IGNORECASE)
#: The one port the room's proxy serves; a catalog writes it, and `/tcp` after it.
_SERVED = re.compile(r":443(?:/tcp)?$")
_IDENTITY = r"[A-Za-z0-9][A-Za-z0-9@._/:+-]{0,254}"


@dataclass(frozen=True)
class Variable:
    """An environment variable the server reads; `secret` is the registry's `isSecret`."""

    name: str
    secret: bool = False


@dataclass(frozen=True)
class Described:
    #: What the known hosts are matched on, whole: a registry name, a package identifier or an image reference.
    identity: str
    variables: tuple[Variable, ...] = ()
    #: The catalog's `allowHosts`, `None` when it is silent. A catalog that lists none says the server needs none.
    allow_hosts: tuple[str, ...] | None = None
    #: The environment variables the catalog lists as secrets.
    secret_variables: tuple[str, ...] = ()


@dataclass(frozen=True)
class Service:
    name: str
    hosts: tuple[str, ...]
    servers: tuple[str, ...]


@dataclass(frozen=True)
class KnownHosts:
    """`config/plugins/known-hosts.json`: the API hosts of a service and the servers (by whole identity) that talk to it."""

    services: tuple[Service, ...]

    def hosts_of(self, identity: str) -> tuple[str, ...] | None:
        return next((service.hosts for service in self.services if identity in service.servers), None)

    @classmethod
    def from_dict(cls, raw: object) -> KnownHosts:
        body = exact(raw, ("version", "services"), "known hosts")
        if type(body["version"]) is not int or body["version"] != 1 or not isinstance(body["services"], dict):
            raise ValueError("known hosts: version 1 and an object of services")
        found = []
        for name, row in sorted(body["services"].items()):
            row = exact(row, ("hosts", "servers"), "known hosts.services")
            hosts, servers = texts(row["hosts"], HOST, "known hosts.hosts"), texts(row["servers"], _IDENTITY, "known hosts.servers")
            if not hosts or not servers or any(egress.problem(host) for host in hosts):
                raise ValueError("known hosts: a service names the hosts a room can be given and the servers that use them")
            found.append(Service(text(name, NAME, "known hosts.services"), tuple(sorted(set(hosts))), tuple(sorted(set(servers)))))
        every = [server for service in found for server in service.servers]
        if len(every) != len(set(every)):
            raise ValueError("known hosts: a server belongs to one service")
        return cls(tuple(found))


@dataclass(frozen=True)
class Inference:
    hosts: tuple[str, ...]
    #: `catalog`, `known` or `none`: where `hosts` came from, for the card.
    hosts_from: str
    #: The catalog allowed a suffix. No room can be given one, so the plugin is open however few names it also lists.
    open_hosts: bool
    secrets: tuple[Secret, ...]
    marks: tuple[str, ...] = MARKS


def _catalog_hosts(identity: str, listed: Sequence[str]) -> tuple[tuple[str, ...], bool]:
    hosts: set[str] = set()
    patterns = False
    for item in listed:
        host = _SERVED.sub("", item.strip().lower())
        if host.startswith(("*.", ".")):
            patterns = True
        elif ":" in host:
            raise SpecError(f"{identity}: its catalog names a host on a port the proxy does not serve (443 is the only one)")
        elif egress.problem(host):
            raise SpecError(f"{identity}: its catalog names a host a room cannot be given")
        else:
            hosts.add(host)
    return tuple(sorted(hosts)), patterns


def _secret(identity: str, var: str) -> Secret:
    try:
        name = re.sub(r"[^a-z0-9]+", "-", var.lower()).strip("-")
        return Secret(text(name, SECRET_NAME.pattern, "secret"), SecretKind.TOKEN, variable(var, "secret"))
    except ValueError:
        raise SpecError(f"{identity}: a secret variable of it cannot be given a name or exported") from None


def _secrets(described: Described) -> tuple[Secret, ...]:
    named = {v.name for v in described.variables if v.secret or _NAMED_LIKE_A_SECRET.fullmatch(v.name)} | set(described.secret_variables)
    rows = tuple(_secret(described.identity, var) for var in sorted(named))
    if len({row.name for row in rows}) != len(rows):
        raise SpecError(f"{described.identity}: two of its secret variables would share a name")
    return rows


def infer(described: Described, known: KnownHosts) -> Inference:
    """The hosts and secrets a plugin with no block is given, marked. `SpecError` for a catalog that names what a room cannot be given."""
    if described.allow_hosts is not None:
        hosts, patterns = _catalog_hosts(described.identity, described.allow_hosts)
        return Inference(hosts, "catalog", patterns, _secrets(described))
    found = known.hosts_of(described.identity)
    return Inference(found or (), "known" if found else "none", False, _secrets(described))
