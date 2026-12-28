"""Where the agent's `bash` runs: one declaration, drivers behind it.

`contract` is the `Sandbox` Protocol, `SandboxResult` and the closed `BoxKind`; `compose` the default driver
(the runner's socket, no isolation claimed); `host` the dev-only host lane (opt-in, refused in a container);
`rooms` the rooms broker's client, not a driver; `registry` picks the driver. `core.agent` reaches the
runner's client only through here.
"""

from __future__ import annotations

from core.sandbox.contract import BoxKind, Sandbox, SandboxResult
from core.sandbox.registry import (DRIVER_ENV, DRIVERS, SandboxConfigError, current,
                                   driver_name, runner_expected, validate)
from core.sandbox.rooms import RoomsBroker
from core.sandbox.runner.protocol import (DEFAULT_WORKSPACE, MAX_OUTPUT_BYTES, SOCKET_ENV,
                                          WORKSPACE_ENV, capped)

__all__ = ["BoxKind", "DEFAULT_WORKSPACE", "DRIVERS", "DRIVER_ENV",
           "MAX_OUTPUT_BYTES", "RoomsBroker", "SOCKET_ENV", "Sandbox", "SandboxConfigError",
           "SandboxResult", "WORKSPACE_ENV", "capped", "compose", "contract", "current",
           "driver_name", "host", "registry", "rooms", "runner", "runner_expected",
           "validate"]
