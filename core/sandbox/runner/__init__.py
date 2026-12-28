"""Where `bash` actually runs: a unix socket that holds no bearer, no mount and no network.

`server` listens; `client` sends one command and reads the answer; `protocol` is the JSON shape and the
child environment; `unpack` unpacks a `fetch_source` repo, link-safe. The gateway decides whether a command
may run; this package only decides where an allowed one executes.
"""

from __future__ import annotations

__all__ = ["client", "protocol", "server", "unpack"]
