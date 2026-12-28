"""Fetching an Agent Plugin package's tarball: a one-shot room of the broker's own (`Broker.run_once`), on the pinned Node image of the npm lock
room, whose whole network is the one host of the URL. The script is constant and the URL is its argument, so nothing a caller sent is ever code.

The room reads the body up to `MAX_BYTES` (a body over it ends the room, and so does any status but 200) and prints it as one line of base64;
the broker answers that line and the size. A redirect is not followed, since the room can reach one host: it ends the room with the host the
redirect names, so the owner can give that address. The broker checks no hash: the console holds the owner's sha256 and the bytes are nothing
to it until they match. The room's Node reads the proxy from its environment, as the npm build does.
"""

from __future__ import annotations

import base64
import binascii
import re

from core.rooms.app.broker import Broker
from core.rooms.domain.fetch import Fetch, parse
from core.workload.fetch import MAX_BYTES
from core.rooms.domain.image import Bases
from core.workload.spec import RoomSpec
from core.rooms.ports import EngineError

__all__ = ["FETCH_SCRIPT", "FETCH_TIMEOUT_S", "Packages", "fetch"]

FETCH_TIMEOUT_S = 90.0
#: argv is `[node, <url>, <max bytes>]`. Exit 1: the fetch failed; 2: a status other than 200; 3: the body is over the bound; 4: a redirect,
#: whose host is printed.
FETCH_SCRIPT = (
    "const [url, max] = process.argv.slice(1);"
    "fetch(url, {redirect: 'manual', signal: AbortSignal.timeout(60000)}).then(async (res) => {"
    " if (res.status >= 300 && res.status < 400) {"
    "  let host = ''; try { host = new URL(res.headers.get('location') || '', url).hostname; } catch (e) { host = ''; }"
    "  console.error('redirect ' + host); process.exit(4); }"
    " if (res.status !== 200) { console.error('status ' + res.status); process.exit(2); }"
    " const parts = []; let size = 0;"
    " for await (const part of res.body) { size += part.length; if (size > Number(max)) { console.error('over ' + max + ' bytes'); process.exit(3); } parts.push(part); }"
    " process.stdout.write(Buffer.concat(parts).toString('base64'));"
    "}).catch((error) => { console.error(String((error.cause && error.cause.code) || error.name)); process.exit(1); });")


def fetch(broker: Broker, bases: Bases, request: Fetch) -> tuple[int, str]:
    """`(size, the body as base64)`, or `EngineError` saying how the fetch ended."""
    spec = RoomSpec(image=bases.npm.lock, command=("node", "-e", FETCH_SCRIPT, request.url, str(MAX_BYTES)), hosts=(request.host,),
                    env={"HOME": "/tmp", "NODE_USE_ENV_PROXY": "1"})
    ran = broker.run_once(spec, FETCH_TIMEOUT_S, (MAX_BYTES + 2) // 3 * 4 + 1)
    last = (ran.stderr.decode("utf-8", "replace").strip().splitlines() or ["no output"])[-1]
    if ran.exit_code == 4:
        named = re.fullmatch(r"redirect ([a-z0-9][a-z0-9.-]{0,251}[a-z0-9])", last)
        raise EngineError(f"this URL redirects to {named[1]}; give the address that serves the package itself" if named
                          else "this URL redirects; give the address that serves the package itself")
    if ran.exit_code != 0:
        raise EngineError(f"the fetch ended with {ran.exit_code}: {last[:120]}")
    try:
        size = len(base64.b64decode(ran.stdout, validate=True))
    except (binascii.Error, ValueError):
        raise EngineError("the fetch's answer was not a body") from None
    if size > MAX_BYTES:
        raise EngineError(f"the fetch's answer is over {MAX_BYTES} bytes")
    return size, ran.stdout.decode("ascii")


class Packages:
    """The fetch of a package's tarball: a use case of its own, beside the images and not under them, since a tarball is not an image."""

    def __init__(self, broker: Broker, bases: Bases) -> None:
        self._broker, self._bases = broker, bases

    def fetch(self, raw: object) -> tuple[int, str]:
        """`(size, base64)` of the tarball at the URL `raw` names (`domain/fetch.py`), read by a one-shot room that reaches that host alone."""
        return fetch(self._broker, self._bases, parse(raw))
