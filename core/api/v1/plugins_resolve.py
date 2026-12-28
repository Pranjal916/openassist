"""`GET /api/v1/plugins/resolve?name=` and `GET /api/v1/plugins/registry?q=`: what a registry name would install, and which servers of the
registry a search by name finds, before anything is installed (`docs/specs/plugins.md`).

The owner's reads, behind the bearer like the rest. The use cases are `core.plugins.app.resolve`; this module wires what they read: the
registry (through the edge, as the install's own principal), the known hosts, the risk profile, the checked list's plugin and space names an
install refuses a server (`taken`, as `install._sought` reads them) and, for a search, the sources the installed plugins came from. Both are registered before `/plugins/{name}`, and `resolve` and `registry` are names the store refuses, so a plugin can never shadow
them. A name that installs nothing is a refusal with its sentence: 400 `bad_name`, 404 `no_such_server`, 409 `ambiguous`, 422
`not_installable`, 502 `registry_answer` (it answered for another server, or a search with no list), 503 `registry_unreachable` or
`store_unreadable`. A search that is not 2 to 64 characters is 400 `bad_query`; a search that finds nothing is an empty list.
"""

from __future__ import annotations

from typing import Any

from fastapi import HTTPException, Request

from core.api.v1._base import guarded
from core.api.v1.spaces import space_route
from core.plugins.adapters import checked, knownhosts, policystore, riskprofile
from core.plugins.adapters.registry import EdgeRegistry
from core.plugins.app import resolve
from core.plugins.domain import origin
from core.plugins.domain.registry import ResolveError
from core.plugins.ports import StoreError, Unavailable

__all__ = ["collaborators", "resolve_name", "search_registry"]

_STATUS = {"bad_name": 400, "bad_query": 400, "not_found": 404, "ambiguous": 409, "not_installable": 422, "different_server": 502}
_ERROR = {"not_found": "no_such_server", "different_server": "registry_answer"}


def _sources() -> frozenset[str]:
    """Where each installed plugin came from (`checked:`, `registry:` or `package:`), off ones included, from its spec's `origin`."""
    store = policystore.files()
    return frozenset(origin.recorded(spec.origin, name).text for name in store.names() if (spec := store.spec(name)) is not None)


def collaborators() -> dict[str, Any]:
    """What a resolve and a search read, each a callable so a test can stand in for the registry without the edge. `taken` reads the console's db."""
    return {"found": EdgeRegistry(), "known": knownhosts.load, "profile": riskprofile.load, "installed": _sources,
            "taken": lambda db: {*checked.load(), *space_route(db).names()}}


def _refused(exc: ResolveError | Unavailable | StoreError) -> HTTPException:
    if isinstance(exc, ResolveError):
        return HTTPException(_STATUS[exc.code], {"error": _ERROR.get(exc.code, exc.code), "detail": str(exc)})
    if isinstance(exc, Unavailable):
        return HTTPException(503, {"error": "registry_unreachable", "detail": str(exc)})
    return HTTPException(503, {"error": "store_unreadable", "detail": str(exc)})


@guarded.get("/plugins/resolve")
def resolve_name(request: Request, name: str = "") -> dict:
    wired = collaborators()
    try:
        return resolve.resolve(name.strip(), wired["found"], wired["known"](), wired["profile"](), wired["taken"](request.app.state.openassist_db))
    except (ResolveError, Unavailable, StoreError) as exc:
        raise _refused(exc) from None


@guarded.get("/plugins/registry")
def search_registry(request: Request, q: str = "") -> dict:
    wired = collaborators()
    try:
        return resolve.search(q, wired["found"], wired["known"](), wired["installed"](), wired["taken"](request.app.state.openassist_db))
    except (ResolveError, Unavailable, StoreError) as exc:
        raise _refused(exc) from None
