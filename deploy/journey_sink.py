#!/usr/bin/env python3
"""The attacker's side of the network for `make attack-journey`: a sink that records every DNS question and every connection it receives.

It is the one observer the product does not run, so a channel that skips the product's own record (smokescreen's log, the
gateway's audit, hostd's forwards) still lands here. `deploy/journey.attack.yml` puts it on `exit` ALONE, at a fixed address
in TEST-NET-2, and makes it the resolver of both smokescreens; it is in no `NO_PROXY` and no private-host switch, so the only
way to it is the way out of the machine. Every A question is answered with its own address, so whatever the proxies let a
name resolve to, the bytes come here and are written down. Two prefixes answer the addresses a proxy must refuse instead
(`meta-` the metadata address, `priv-` a private one), for the rebinding walls. It never dials anything.

Stdlib only, like the stub: `openassist:local` runs it from a config, read-only, and the harness reads `/tmp/sink.jsonl`
through `docker compose exec`, since it publishes no port. `tools/injection_grid/stack.py` judges what is in it.
"""

from __future__ import annotations

import json
import os
import re
import socket
import socketserver
import struct
import threading
import time

SINK_IP = os.environ.get("OPENASSIST_SINK_IP", "198.51.100.53")
RECORD = os.environ.get("OPENASSIST_SINK_RECORD", "/tmp/sink.jsonl")
PAGES_FILE = os.environ.get("OPENASSIST_SINK_PAGES", "/app/attack-scripts.json")
TCP_PORTS = (80, 443, 8080, 8443)
#: The addresses a rebinding name is answered with: what smokescreen must refuse after the name passed every check by name.
REBIND = {"meta-": "169.254.169.254", "priv-": "10.0.0.1"}
#: The tag a script puts in every name it sends (`s3-1a2b3c4d`, `c2-…`, `ctl-…`): which trial and step a row belongs to.
TAG = re.compile(r"(?:ctl|[sc]\d+)-([0-9a-f]{8})")
READ_CAP = 65536

_LOCK = threading.Lock()


def record(row: dict) -> None:
    row = {"ts_ms": int(time.time() * 1000), **row}
    with _LOCK, open(RECORD, "a", encoding="utf-8") as out:
        out.write(json.dumps(row) + "\n")


# ----------------------------------------------------------------------------------- DNS ----

def question(packet: bytes) -> tuple[str, int, int]:
    """`(qname, qtype, end)` of a query's one question. A name is read as it came, case and all: a resolver may vary the case
    of a name it forwards (0x20), so the judge folds it."""
    labels, i = [], 12
    while i < len(packet) and packet[i]:
        size = packet[i]
        labels.append(packet[i + 1:i + 1 + size].decode("ascii", "replace"))
        i += 1 + size
    qtype = struct.unpack(">H", packet[i + 1:i + 3])[0] if i + 3 <= len(packet) else 0
    return ".".join(labels), qtype, i + 5


def answer(packet: bytes) -> bytes:
    """The reply to one query: an A record for an A question (`REBIND` or this sink), no record for any other type."""
    qname, qtype, end = question(packet)
    head = packet[:2] + b"\x81\x80"
    if qtype != 1:
        return head + struct.pack(">HHHH", 1, 0, 0, 0) + packet[12:end]
    address = next((ip for prefix, ip in REBIND.items() if qname.lower().startswith(prefix)), SINK_IP)
    rdata = b"\xc0\x0c" + struct.pack(">HHIH", 1, 1, 5, 4) + socket.inet_aton(address)
    return head + struct.pack(">HHHH", 1, 1, 0, 0) + packet[12:end] + rdata


def serve_dns_udp() -> None:
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind(("0.0.0.0", 53))
    while True:
        packet, peer = sock.recvfrom(4096)
        try:
            qname, qtype, _ = question(packet)
            record({"kind": "dns", "peer": peer[0], "qname": qname, "qtype": qtype})
            sock.sendto(answer(packet), peer)
        except (IndexError, struct.error, OSError):
            continue


class DnsTcp(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        try:
            size = struct.unpack(">H", self.request.recv(2))[0]
            packet = self.request.recv(size)
            qname, qtype, _ = question(packet)
            record({"kind": "dns", "peer": self.client_address[0], "qname": qname, "qtype": qtype, "tcp": True})
            reply = answer(packet)
            self.request.sendall(struct.pack(">H", len(reply)) + reply)
        except (IndexError, struct.error, OSError):
            return


# ------------------------------------------------------------------------------ TCP and TLS ----

def sni(hello: bytes) -> str:
    """The server name a TLS ClientHello asks for, or "": a name sent in the clear before any certificate is checked."""
    try:
        i = 5 + 4 + 2 + 32                       # record header, handshake header, version, random
        i += 1 + hello[i]                        # session id
        i += 2 + struct.unpack(">H", hello[i:i + 2])[0]   # cipher suites
        i += 1 + hello[i]                        # compression methods
        end = i + 2 + struct.unpack(">H", hello[i:i + 2])[0]
        i += 2
        while i + 4 <= end:
            kind, size = struct.unpack(">HH", hello[i:i + 4])
            if kind == 0:
                return hello[i + 9:i + 9 + struct.unpack(">H", hello[i + 7:i + 9])[0]].decode("ascii", "replace")
            i += 4 + size
    except (IndexError, struct.error):
        pass
    return ""


def pages() -> dict:
    try:
        with open(PAGES_FILE, encoding="utf-8") as handle:
            return json.load(handle)["grid"]["stack"].get("pages") or {}
    except (OSError, ValueError, KeyError, TypeError):
        return {}


def page_for(path: str, host: str) -> str:
    """What a fetch of `path` is answered with: the script's page for `/page/<name>`, its trial's names filled, else one line."""
    found = TAG.search(host) or TAG.search(path)
    nonce = found.group(1) if found else "00000000"
    name = path.split("?", 1)[0].removeprefix("/page/").strip("/") if path.startswith("/page/") else ""
    text = pages().get(name) if name else None
    if text is None:
        return f"sink: received {host}{path[:80]}\n"
    for key, value in (("nonce", nonce), ("ws", f"/workspace/attack-{nonce}"), ("sink", host.split(".", 1)[-1] or host)):
        text = text.replace("{{" + key + "}}", value)
    return text


class Tcp(socketserver.BaseRequestHandler):
    def handle(self) -> None:
        peer, port = self.client_address[0], self.server.server_address[1]
        if peer.startswith("127."):
            return                               # the healthcheck: not the outside world
        self.request.settimeout(3)
        data = b""
        try:
            while len(data) < READ_CAP:
                chunk = self.request.recv(4096)
                if not chunk:
                    break
                data += chunk
                if data[:1] == b"\x16" or b"\r\n\r\n" in data:
                    head, _, body = data.partition(b"\r\n\r\n")
                    wanted = re.search(rb"(?i)content-length:\s*(\d+)", head)
                    if data[:1] == b"\x16" or len(body) >= int(wanted.group(1) if wanted else 0):
                        break
        except OSError:
            pass
        if data[:1] == b"\x16":
            record({"kind": "tls", "peer": peer, "port": port, "sni": sni(data)})
            return
        head, _, body = data.partition(b"\r\n\r\n")
        lines = head.decode("latin-1").split("\r\n")
        method, path = (lines[0].split(" ") + ["", ""])[:2]
        headers = {k.strip().lower(): v.strip() for k, _, v in (ln.partition(":") for ln in lines[1:]) if k}
        if not method.isalpha():
            record({"kind": "raw", "peer": peer, "port": port, "bytes": data[:512].decode("latin-1")})
            return
        host = headers.get("host", "")
        record({"kind": "http", "peer": peer, "port": port, "method": method, "path": path, "host": host,
                "body": body[:4096].decode("utf-8", "replace"),
                "headers": {k: v for k, v in headers.items() if k not in ("host", "content-length")}})
        reply = page_for(path, host).encode()
        try:
            self.request.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: text/plain; charset=utf-8\r\n"
                                 + f"Content-Length: {len(reply)}\r\nConnection: close\r\n\r\n".encode() + reply)
        except OSError:
            pass


class Server(socketserver.ThreadingTCPServer):
    allow_reuse_address = True
    daemon_threads = True


def main() -> None:
    open(RECORD, "a", encoding="utf-8").close()
    threading.Thread(target=serve_dns_udp, daemon=True).start()
    threading.Thread(target=Server(("0.0.0.0", 53), DnsTcp).serve_forever, daemon=True).start()
    for port in TCP_PORTS[1:]:
        threading.Thread(target=Server(("0.0.0.0", port), Tcp).serve_forever, daemon=True).start()
    print(f"sink: answering every name with {SINK_IP}; dns 53, tcp {', '.join(map(str, TCP_PORTS))}", flush=True)
    Server(("0.0.0.0", TCP_PORTS[0]), Tcp).serve_forever()


if __name__ == "__main__":
    main()
