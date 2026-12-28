"""The broker's one-shot that reads the certificate a host of the owner's own network presents (HL0, D8; `trust.py` says what it is for).

**ITS `rejectUnauthorized: false` IS THE ONLY ONE IN THE PRODUCT.** It reads the certificate and verifies nothing, because the comparison with the pin
that follows it (`app/pinned.py`) is the verification; `tests/rooms/test_lan_trust.py` holds that no other file says it. It is a room like any other:
made in a proxy of its own that allows the one entry, with no secret, no folder and no environment but `HOME`.
"""

from __future__ import annotations

from core.workload.lan import Lan
from core.workload.spec import RoomSpec

__all__ = ["PROBE_SCRIPT", "PROBE_TIMEOUT_S", "is_probe", "probe"]

PROBE_TIMEOUT_S = 45.0
#: argv is `[node, -e, script, host, port]`; the proxy is read from `HTTPS_PROXY`, which the broker set for the room. Exit 1: the connection failed;
#: 2: the proxy refused it. Stdout is the leaf certificate's DER as base64, and nothing else.
PROBE_SCRIPT = (
    "const http = require('http'), tls = require('tls');"
    "const [host, port] = process.argv.slice(1); const proxy = new URL(process.env.HTTPS_PROXY);"
    "const fail = (why, code) => { console.error(why); process.exit(code); };"
    "const req = http.request({host: proxy.hostname, port: Number(proxy.port), method: 'CONNECT', path: host + ':' + port, timeout: 20000});"
    "req.on('connect', (res, socket) => {"
    " if (res.statusCode !== 200) fail('proxy ' + res.statusCode, 2);"
    " const seen = tls.connect({socket, servername: host, rejectUnauthorized: false}, () => {"
    "  const leaf = seen.getPeerCertificate(true);"
    "  process.stdout.write(leaf && leaf.raw ? leaf.raw.toString('base64') : '', () => process.exit(0)); });"
    " seen.on('error', (e) => fail(String(e.code || e.name), 1)); });"
    "req.on('error', (e) => fail(String((e.cause && e.cause.code) || e.code || e.name), 1));"
    "req.on('timeout', () => fail('timeout', 1)); req.end();")


def probe(image: str, entry: Lan) -> RoomSpec:
    """The broker's one-shot that reads what `entry`'s host presents: the pinned Node image (`bases.json`), a constant script, the host and port as
    arguments, and the entry as its whole network, so it is made in a proxy of its own like the plugin's room is."""
    return RoomSpec(image=image, command=("node", "-e", PROBE_SCRIPT, entry.host, str(entry.port)), lan=(entry,), env={"HOME": "/tmp"})


def is_probe(spec: RoomSpec, image: str) -> bool:
    """Whether `spec` is `probe(image, entry)` for its one entry, `image` being the Node image `bases.json` pins: the one room of the broker's own
    that may carry a `lan` entry. With no `image` nothing is."""
    return bool(image) and len(spec.lan) == 1 and spec.lan[0].scheme == "https" and spec == probe(image, spec.lan[0])
