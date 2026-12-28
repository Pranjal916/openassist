"""The vault behind the `Vault` port: hostd's one route for a room's start, over the hop socket.

The broker presents the sentinel's ticket with room, plugin, trace, digest and the spec's secret names; hostd spends
it, re-derives the room, refuses any other, and answers the values once, the offered tools and the secret layout.
No proxy is involved.

An install room is offered no tools and holds no secret, host or folder. Any room with a secret, host or folder
must get a non-empty tool list, or the vault misread the spec and the start fails; `[""]` is no list. A 4xx is the
vault's refusal in its own value-free words; anything else is a vault that could not answer.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from typing import Any

from core.workload import layout
from core.workload.spec import Refused, RoomSpec
from core.rooms.ports import Handover, SecretsUnavailable
from core.util import hops

__all__ = ["DEFAULT_URL", "HostdVault", "URL_ENV"]

#: Where the vault is. In the stack the name is the hop table's `vault`, which `core.util.hops` turns into its socket.
URL_ENV = "OPENASSIST_VAULT_URL"
DEFAULT_URL = "http://vault"
TIMEOUT_S = 10.0
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), hops.HopHandler)


def _why(failure: urllib.error.HTTPError) -> str:
    try:
        detail: Any = json.loads(failure.read()).get("detail")
    except (OSError, http.client.HTTPException, ValueError, AttributeError):   # a truncated body is the code alone
        detail = None
    if isinstance(detail, dict):
        detail = detail.get("error")
    return str(detail)[:200] if detail else f"HTTP {failure.code}"


class HostdVault:
    def __init__(self, url: str = DEFAULT_URL, *, opener: urllib.request.OpenerDirector = OPENER) -> None:
        self._url, self._opener = url, opener

    def hand_over(self, room: str, spec: RoomSpec, ticket: str, trace: str) -> Handover:
        asked = {"plugin": spec.plugin, "trace": trace, "spec_digest": spec.spec_digest,
                 "secret_names": list(spec.secret_names), "ticket": ticket}
        try:
            request = urllib.request.Request(f"{self._url}/v1/rooms/{room}/secrets", method="POST",
                                             data=json.dumps(asked).encode(),
                                             headers={"Content-Type": "application/json"})
            with self._opener.open(request, timeout=TIMEOUT_S) as reply:
                answer = json.loads(reply.read())
                values, tools, rows = answer.get("secrets"), answer.get("tools"), answer.get("layout", [])
        except urllib.error.HTTPError as failure:
            if 400 <= failure.code < 500:
                raise Refused("secret_refused", f"the vault refused: {_why(failure)}") from None
            raise SecretsUnavailable(f"the vault failed (HTTP {failure.code})") from None
        except (OSError, http.client.HTTPException, ValueError, AttributeError) as failure:
            raise SecretsUnavailable(f"the vault did not answer ({type(failure).__name__})") from None
        if not (isinstance(values, dict) and set(values) == set(spec.secret_names)
                and all(isinstance(value, str) for value in values.values())):
            raise SecretsUnavailable("the vault answered other secrets than the spec names")
        if not (isinstance(tools, list) and all(isinstance(tool, str) and tool for tool in tools)):
            raise SecretsUnavailable("the vault named no tools for the room")
        if not tools and (spec.secret_names or spec.hosts or spec.lan or spec.mounts):
            raise SecretsUnavailable("the vault named no tools for a room that holds a secret, reaches a host or is given a folder")
        try:
            places = layout.places(rows, spec.secret_names)
        except ValueError:
            raise SecretsUnavailable("the vault answered a layout that is not for the spec's secrets") from None
        return Handover(values, tuple(tools), places)
