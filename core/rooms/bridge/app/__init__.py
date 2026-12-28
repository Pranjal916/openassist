"""One room's MCP session: `initialize`, `tools/list` and `tools/call` on the SDK's `ClientSession`, each under a deadline
and a byte allowance. It reaches the stream only through `core.rooms.bridge.ports`.
"""

__all__ = ["session"]
