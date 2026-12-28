"""The bridge's edges: the room's stream as the SDK's transport (`stream`), the process per room (`child`), the parent that
accepts the broker on its hop socket (`serve`) and the broker's end of that socket (`client`).
"""

__all__ = ["child", "client", "serve", "stream"]
