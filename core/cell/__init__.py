"""The room: the process that does the doing, with no route off the machine.

`app.py` is its FastAPI app; `api.py` its small HTTP surface (a turn or a scheduled occurrence, pushed from
the console under a capability). It holds no credential and publishes no port: that is `core.api` and `hostd`.
"""

from core.cell.app import create_app, serve

__all__ = ["create_app", "serve", "app"]
