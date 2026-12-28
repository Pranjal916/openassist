"""The sentinel's room-start ticket for an install, asked as the install's own principal, its `/reload` and its account of each plugin.

An install runs in the console, not in a turn: it begins a turn of its own under the `plugin-install` job (`config/policy.json`
`jobs`), whose scope admits the room start and no other tool and whose capability names no parent, so no run's lineage or taint
reaches it. The capability is in flight for the ask and ends with the install, whichever way it ends.
"""

from __future__ import annotations

import json
import urllib.request
import uuid
from collections.abc import Callable, Mapping
from typing import Any

from core.plugins.app.roomspec import PluginRoom
from core.plugins.ports import PluginHealth, Unavailable
from core.workload.spec import RoomSpec
from core.security import capability, gateway_client, roomticket, turn

__all__ = ["InstallTickets", "PRINCIPAL", "Reloader", "SentinelHealth"]

#: The `jobs` entry of `config/policy.json` the install's capability is minted from: the principal is `job:plugin-install`.
PRINCIPAL = "plugin-install"


class InstallTickets:
    def __init__(self, begin: Callable[..., str] = turn.begin_turn, end: Callable[[str], None] = turn.end_turn) -> None:
        self._begin, self._end = begin, end

    def mint(self, spec: RoomSpec, trace: str) -> str:
        try:
            held = self._begin(trace, job=PRINCIPAL)
        except turn.MintRefused as exc:
            raise Unavailable(str(exc)) from None
        with capability.use(held):
            ticket, why = roomticket.room_ticket(PluginRoom(spec, ()), trace_id=trace, span_id=uuid.uuid4().hex)
        if ticket is None:
            raise Unavailable(why)
        return ticket.ticket

    def release(self, trace: str) -> None:
        self._end(trace)


class Reloader:
    """The sentinel's `/reload`, which reads the plugin store with the rest of its policy (the console holds the grant, `services.sentinel`).
    A plugin written since the last reload is off with the code `reload_pending` until this has answered."""

    def __init__(self, reload: Callable[[], str] = gateway_client.reload) -> None:
        self._reload = reload

    def reload(self) -> str:
        try:
            return self._reload()
        except Exception as exc:                                                         # noqa: BLE001
            return f"{type(exc).__name__}: {exc}"


def _healthz() -> Mapping[str, Any]:
    request = urllib.request.Request(f"{gateway_client.gateway_url()}/healthz", headers=gateway_client.bearer_headers())
    with gateway_client.NO_PROXY_OPENER.open(request, timeout=3.0) as response:
        answer = json.loads(response.read().decode())
    if not isinstance(answer, dict):
        raise ValueError("not an object")
    return answer


class SentinelHealth:
    """The sentinel's `/healthz` as the bearer holder reads it: which plugins of the store it loaded and why one is off. Without the bearer
    it names no plugin and no policy hash, and it omits `plugins` when it holds none, so the hash is what says the bearer was taken."""

    def __init__(self, fetch: Callable[[], Mapping[str, Any]] = _healthz) -> None:
        self._fetch = fetch

    def plugins(self) -> Mapping[str, PluginHealth] | None:
        try:
            body = self._fetch()
            rows = body.get("plugins") or []
            if not body.get("policy_sha256") or not isinstance(rows, list):
                return None
            return {str(row["name"]): PluginHealth(row.get("on") is True, str(row.get("code") or ""), str(row.get("reason") or ""))
                    for row in rows}
        except (OSError, ValueError, KeyError, TypeError, AttributeError):
            return None
