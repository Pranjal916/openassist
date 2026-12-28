"""`GET /plugins/resolve?name=` and `GET /plugins/registry?q=`: what a registry name would install, and what a search finds.

A preview: the record's package and variables, inference's room (every field marked), and the tier, floored at
`high` (a registry says nothing of hosts, tools, scopes or maintenance); the card rescores it. A search reads
each hit through `byname.read` as its name would be, so search, preview and install agree; runnable hits come
first. A hit counts as installed only by its spec's recorded origin. Nothing is installed or started.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any, Protocol

from core.plugins.app import byname
from core.plugins.domain import describe, infer, registry, registry_entry, risk
from core.plugins.domain.registry import ResolveError
from core.plugins.ports import Registry

__all__ = ["RegistrySearch", "resolve", "search"]


class RegistrySearch(Protocol):
    """The registry listing searched by `term` through the edge; `Unavailable` when unaskable or not a JSON object."""

    def search(self, term: str) -> Mapping[str, Any]: ...


def resolve(name: str, found: Registry, known: infer.KnownHosts, profile: risk.Profile, taken: Collection[str] = ()) -> dict[str, Any]:
    """The preview for `name`, or `ResolveError` saying why not; `taken` are checked names the install refuses."""
    server, inferred = byname.read(name, found, known, taken)
    scored = risk.assess(risk.Inputs(risk.Publisher.OTHER, False, risk.host_class(inferred.hosts, patterns=inferred.open_hosts),
                                     inferred=inferred.marks), profile)
    return {
        "source": server.source, "name": server.name, "version": server.version, "title": server.title, "description": server.description,
        "status": server.status, "repository": server.repository, "digest": server.digest,
        "image": {"kind": server.image.kind.value, "ref": server.image.ref},
        "variables": [{"name": o.name, "secret": o.secret, "required": o.required} for o in server.variables],
        "hosts": list(inferred.hosts), "hosts_from": inferred.hosts_from,
        "secrets": [{"name": row.name, "kind": row.kind.value, "var": row.var} for row in inferred.secrets],
        "inferred": list(inferred.marks), "dependencies_reviewed": False,
        "tier": scored.tier.value, "tier_rule": scored.rule, "tier_reason": scored.reason, "tier_floored": scored.floored,
    }


class _Answered:
    """The record a search already answered, read again by its name: no second trip to the registry for a hit."""

    def __init__(self, record: Mapping[str, Any]) -> None:
        self._record = record

    def record(self, name: str) -> Mapping[str, Any] | None:
        return self._record


def _hit(record: Mapping[str, Any], known: infer.KnownHosts, installed: Collection[str], taken: Collection[str]) -> dict[str, Any]:
    server = record["server"]
    name = str(server["name"])
    repository = server.get("repository")
    link = repository.get("url") if isinstance(repository, Mapping) else None
    row: dict[str, Any] = {
        "name": name, "source": registry.source_of(name), "title": describe.summary(str(server.get("title") or "")) or name.partition("/")[2],
        "publisher": registry.publisher_of(name), "description": describe.summary(str(server.get("description") or "")),
        "version": describe.summary(str(server.get("version") or "")),
        "repository": link if isinstance(link, str) and link.startswith("https://") and len(link) <= 200 else "",
    }
    try:
        resolved, _ = byname.read(name, _Answered(record), known, taken)
    except ResolveError as exc:
        return {**row, "installable": False, "why": str(exc)}
    return {**row, "installable": True, "status": resolved.status, "plugin": registry_entry.plugin_name(name), "installed": row["source"] in installed}


def _rank(term: str, hit: Mapping[str, Any]) -> tuple[int, int, int, str]:
    words = term.casefold()
    own = words in f"{hit['name'].partition('/')[2]} {hit['title']}".casefold()
    return (0 if hit["installable"] else 1, 0 if own else 1, 1 if hit.get("status") == "deprecated" else 0, hit["name"].casefold())


def search(term: str, found: RegistrySearch, known: infer.KnownHosts, installed: Collection[str] = (), taken: Collection[str] = ()) -> dict[str, Any]:
    """`{query, servers, more}`: search hits with publisher and `installable` (`why` if not, `installed` by origin).

    `ResolveError` for a bad term or answer; `Unavailable` passes through."""
    registry.search_url(term)
    records, more = registry.listing(found.search(term))
    hits = sorted((_hit(record, known, installed, taken) for record in records), key=lambda hit: _rank(term.strip(), hit))
    return {"query": term.strip(), "servers": hits, "more": more}
