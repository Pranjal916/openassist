"""The vault's side of a chat channel as the channels service asks for it: hostd's entry routes (`hostd/routes/channels.py`) over the hop
socket, with no bearer: the uid is the credential, and hostd opens those routes to this service's alone.

`get` is the token and the binding, read once per connect and handed to one adapter; nothing here keeps it. A 400 is hostd's refusal of the
entry, said in its words (which never carry a value); anything else hostd could not answer is `VaultAwayError`.
"""

from __future__ import annotations

import http.client
import json
import urllib.error
import urllib.request
from collections.abc import Callable
from typing import Any

from core.util import hops

__all__ = ["DEFAULT_URL", "Lender", "URL_ENV", "VaultAwayError"]

URL_ENV = "OPENASSIST_VAULT_URL"
DEFAULT_URL = "http://vault"
TIMEOUT_S = 10.0

#: method, path, body -> (status, answer). Tests pass one that calls hostd's app in process.
Fetch = Callable[[str, str, dict[str, Any] | None], tuple[int, Any]]


class VaultAwayError(RuntimeError):
    """hostd did not answer, or answered something other than an entry or a refusal."""


def _over_the_hop(url: str) -> Fetch:
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), hops.HopHandler)

    def fetch(method: str, path: str, body: dict[str, Any] | None) -> tuple[int, Any]:
        data = None if body is None else json.dumps(body).encode()
        asked = urllib.request.Request(f"{url}{path}", data=data, method=method, headers={"Content-Type": "application/json"})
        try:
            with opener.open(asked, timeout=TIMEOUT_S) as reply:
                return int(reply.status), json.loads(reply.read() or b"{}")
        except urllib.error.HTTPError as refused:
            try:
                return refused.code, json.loads(refused.read() or b"{}")
            except (OSError, http.client.HTTPException, ValueError):
                return refused.code, {}
        except (OSError, http.client.HTTPException, ValueError) as exc:
            raise VaultAwayError(f"the vault did not answer ({type(exc).__name__})") from None

    return fetch


class Lender:
    def __init__(self, fetch: Fetch | None = None, *, url: str = DEFAULT_URL) -> None:
        self._fetch = fetch or _over_the_hop(url)

    def _ask(self, method: str, platform: str, body: dict[str, Any] | None = None) -> tuple[int, Any]:
        status, got = self._fetch(method, f"/v1/channels/{platform}/entry", body)
        if status == 400:
            raise ValueError(str(got.get("detail") if isinstance(got, dict) else "") or "the vault refused the entry")
        if status not in (200, 404) or not isinstance(got, dict):
            raise VaultAwayError(f"the vault answered HTTP {status}")
        return status, got

    def get(self, platform: str) -> dict[str, Any] | None:
        status, got = self._ask("GET", platform)
        return got if status == 200 else None

    def put(self, platform: str, entry: dict[str, Any]) -> None:
        if self._ask("PUT", platform, entry)[0] != 200:
            raise VaultAwayError("the vault did not store the entry")

    def delete(self, platform: str) -> bool:
        status, got = self._ask("DELETE", platform)
        return status == 200 and bool(got.get("forgotten"))
