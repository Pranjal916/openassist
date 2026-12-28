"""Which hop-named caller may reach which route of the broker.

The hop table (`deploy/uids.table`) says who may connect to the broker's socket and stays that: one row per pair, no column for a
route. This is the other half, in the shape of `hostd/identity.py`: for each route, the callers it answers, checked against the name
the hop gate gave the connection (`core/util/hops.gated` sets it as the request's client). A route no entry names answers nobody.

The image routes are the console's alone: an image is pulled or removed on an install or an uninstall, which run in the console,
and the agent holds no say in what the daemon fetches or which image a plugin's next start finds. The console also starts and stops
rooms (an install room lists a server's tools; an uninstall stops the plugin's rooms), on the sentinel's ticket like every start;
a call into a room stays the agent's. Why a plugin's last start was refused is the console's alone as well: the sentence names the folder
the owner chose, and it is read for the owner's page. So is the owner's Try now on a plugin whose starts keep failing (`/v1/plugins/{plugin}/rest`): the agent's room stop never lifts a rest, and it cannot. So is the listing of a host folder's folders, for the owner's folder picker, and what a turn's rooms sent out (the hosts they asked for, from the proxies' own logs). `agree` is the start-time check that this list and the hop table name the same callers, so a
caller the table admits is never left without a statement and an entry never grants a route to a service the table does not admit.
A route is granted by its template, as `app.openapi()` writes it.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass

__all__ = ["CALLEE", "Grants", "GrantsError", "ROUTES", "agree"]

CALLEE = "rooms"
ROUTES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("/healthz", ("agent", "console", "rooms")),
    ("/v1/rooms", ("agent", "console")),
    ("/v1/rooms/{room}", ("agent", "console")),
    ("/v1/rooms/{room}/call", ("agent",)),
    ("/v1/images", ("console",)),
    ("/v1/images/{key}", ("console",)),
    ("/v1/images/progress/{request}", ("console",)),
    ("/v1/packages", ("console",)),
    ("/v1/plugins/{plugin}/refusal", ("console",)),
    ("/v1/plugins/{plugin}/rest", ("console",)),
    ("/v1/folders", ("console",)),
    ("/v1/egress", ("console",)),
)


class GrantsError(ValueError):
    """The routes and the hop table disagree about who may call the broker; the message names the caller."""


@dataclass(frozen=True)
class Grants:
    routes: tuple[tuple[str, tuple[str, ...]], ...] = ROUTES

    def allows(self, caller: str, route: str) -> bool:
        return any(caller in callers for path, callers in self.routes if path == route)

    def callers(self) -> frozenset[str]:
        return frozenset(caller for _, callers in self.routes for caller in callers)

    def paths(self) -> frozenset[str]:
        return frozenset(path for path, _ in self.routes)


def agree(grants: Grants, admitted: Iterable[str]) -> None:
    """Raises `GrantsError` naming the first caller the hop table admits to the broker that no route grants, or that a route
    grants and the table does not admit."""
    admitted = frozenset(admitted)
    for name in sorted(admitted - grants.callers()):
        raise GrantsError(f"the hop table admits {name} to {CALLEE}, so a route must be granted to it (core/rooms/domain/grants.py)")
    for name in sorted(grants.callers() - admitted):
        raise GrantsError(f"a route is granted to {name}, which the hop table does not admit to {CALLEE}")
