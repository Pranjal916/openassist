"""A request to fetch an Agent Plugin package's tarball (`docs/specs/plugins.md`), closed like an image request.

The fetch is a one-shot room of the broker's own on its pinned Node image (`app/fetch.py`), whose network is the one host of the URL: the
proxy's ACL lists exact names and no port, so the URL is `https://<host>/<path>` and nothing else (no port, userinfo, query or fragment, and no
redirect is followed, since a redirect would leave the one host the room can reach). A name the ACL cannot hold (an address, a name only
this network answers) is refused as it is for any room. The sha256 the owner pinned is not here: the console checks it, and the broker's
answer is bytes the console trusts no further than that check.
"""

from __future__ import annotations

import re
from collections.abc import Mapping
from dataclasses import dataclass

from core.workload.egress import problem
from core.workload.fetch import MAX_URL, URL, host_of
from core.workload.spec import Refused

__all__ = ["FetchError", "Fetch", "parse"]

_URL = re.compile(URL)


class FetchError(ValueError):
    """The request is not a fetch request. The message names the field and never echoes a value."""


@dataclass(frozen=True)
class Fetch:
    url: str
    host: str


def parse(raw: object) -> Fetch:
    if not isinstance(raw, Mapping) or set(raw) != {"url"}:
        raise FetchError("fetch: an object of url alone")
    url = raw["url"]
    if not (isinstance(url, str) and len(url) <= MAX_URL and _URL.fullmatch(url)):
        raise FetchError("fetch.url: https://<host>/<path>, with no port, userinfo, query or fragment, and no dot segment")
    host = host_of(url)
    if refused := problem(host):
        raise Refused(*refused)
    return Fetch(url, host)
