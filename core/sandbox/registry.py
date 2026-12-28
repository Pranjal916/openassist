"""Which driver `bash` uses: `OPENASSIST_SANDBOX_DRIVER`, read on each call. Unset is `compose`; anything
unknown refuses, naming the key. The host lane needs `host` named outright and refuses inside a container;
`compose` without a socket answers `runner_unavailable`."""

from __future__ import annotations

import os

from core.runtime import in_container
from core.sandbox.compose import ComposeSandbox
from core.sandbox.contract import Sandbox
from core.sandbox.host import HostSandbox

__all__ = ["DRIVERS", "DRIVER_ENV", "SandboxConfigError", "current", "driver_name",
           "runner_expected", "validate"]

DRIVER_ENV = "OPENASSIST_SANDBOX_DRIVER"
DRIVERS = ("compose", "host")


class SandboxConfigError(ValueError):
    """The driver choice cannot be honoured; the message names the key."""


def driver_name() -> str:
    raw = os.environ.get(DRIVER_ENV)
    if raw is None:
        return "compose"
    if raw not in DRIVERS:
        raise SandboxConfigError(
            f"{DRIVER_ENV}={raw!r} is not one of {', '.join(DRIVERS)}")
    if raw == "host" and in_container():
        raise SandboxConfigError(
            f"{DRIVER_ENV}=host is refused inside a container: the host lane runs bash in this "
            f"process, and a container's bash goes to its runner")
    return raw


def current(*, allow_host: bool = True) -> Sandbox:
    """The driver for this call. `allow_host=False` is for a caller bound to an executor outside this process:
    with no runner socket it gets compose (`runner_unavailable`), never the host."""
    name = driver_name()
    if name == "host" and allow_host:
        return HostSandbox()
    return ComposeSandbox()


def runner_expected() -> bool:
    """True wherever `bash` is routed to an executor that is not this process: every driver but
    `host`, the one lane with no runner to be down."""
    return driver_name() != "host"


def validate() -> None:
    """Refuse at start: raises `SandboxConfigError` for a driver name that is not one."""
    driver_name()
