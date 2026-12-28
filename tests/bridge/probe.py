"""The MCP servers the bridge's walls talk to."""

from __future__ import annotations

import asyncio
import json
import sys

INIT = {"protocolVersion": "2025-11-25", "capabilities": {}, "serverInfo": {"name": "probe", "version": "0"}}
TOOLS = [{"name": "go", "description": "d", "inputSchema": {"type": "object"}}]
NOTICE = json.dumps({"jsonrpc": "2.0", "method": "notifications/message",
                     "params": {"level": "info", "data": "x"}}).encode() + b"\n"
RAW_BYTES = 64 << 20
IDLE_CHATTER = 2 << 20
RAN = {"content": [{"type": "text", "text": "ran"}]}
#: What the `ok` server says it is for when it initialises: the text a catalogue line is made from.
INSTRUCTIONS = "Probe server: echo text back.\nA second line the catalogue does not use."


def structure(n: int) -> bytes:
    return b"[" + b"{}," * (n // 3 - 1) + b"{}]"


def notification(n: int) -> bytes:
    head = b'{"jsonrpc":"2.0","method":"notifications/message","params":{"level":"info","data":'
    return head + structure(n) + b"}}\n"


def blowup(ident: int, n: int) -> bytes:
    return b'{"jsonrpc":"2.0","id":%d,"result":{"content":[],"structuredContent":{"x":' % ident + structure(n) + b"}}}\n"


def exact(ident: int, total: int) -> bytes:
    head = b'{"jsonrpc":"2.0","id":%d,"result":{"content":[{"type":"text","text":"' % ident
    middle, tail = b'"}],"structuredContent":{"result":"', b'"}}}\n'
    fill = total - len(head) - len(middle) - len(tail)
    return head + b"A" * (fill - fill // 2) + middle + b"A" * (fill // 2) + tail


def sdk_server():
    from mcp.server.mcpserver import MCPServer
    server = MCPServer("probe", instructions=INSTRUCTIONS)

    @server.tool()
    def echo(text: str) -> str:
        """Echo."""
        return text

    @server.tool()
    def big(n: int) -> str:
        """An answer of n bytes."""
        return "A" * n

    @server.tool()
    async def hang() -> str:
        """Never answers."""
        await asyncio.sleep(3600)
        return ""

    sys.stderr.write("probe: started\n")
    sys.stderr.flush()
    server.run("stdio")


def faulty(mode: str) -> None:
    out = sys.stdout.buffer
    sys.stderr.write("probe: started\n")
    sys.stderr.flush()
    if mode == "banner":
        out.write(b"Welcome to probe server v1\n")
        out.flush()
    for line in sys.stdin:
        message = json.loads(line)
        method, ident = message.get("method"), message.get("id")
        reply = {"jsonrpc": "2.0", "id": ident, "result": RAN}
        if method == "initialize":
            reply["result"] = INIT
        elif method == "tools/list":
            reply["result"] = {"tools": TOOLS}
        elif method != "tools/call":
            continue
        elif mode == "blowup":
            reply = None
            out.write(blowup(ident, message["params"]["arguments"]["n"]))
        elif mode == "exact":
            reply = None
            out.write(exact(ident, message["params"]["arguments"]["n"]))
        elif mode == "garbage":
            reply = None
            out.write(b"not json at all\n")
        elif mode in ("raw", "chatter"):
            for _ in range(RAW_BYTES // 65536 if mode == "raw" else 0):
                out.write(b"A" * 65536)
                out.flush()
            while True:
                out.write(NOTICE)
        if reply is not None:
            out.write(json.dumps(reply).encode() + b"\n")
        if method == "tools/list" and mode == "idle":
            out.write(NOTICE * (IDLE_CHATTER // len(NOTICE)))
        if method == "tools/list" and mode == "idle-big":
            out.write(notification(3 << 20) + NOTICE)
        out.flush()


if __name__ == "__main__":
    sdk_server() if sys.argv[1] == "ok" else faulty(sys.argv[1])
