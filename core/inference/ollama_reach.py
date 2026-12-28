"""Why the containers cannot reach Ollama here, and the fix, for `./install.sh doctor` and the console.

Stdlib only, Python 3.9 syntax, no `core` import: `deploy/doctor.py` loads it by path on the host.

Docker Engine on Linux does not forward `host.docker.internal` to loopback, so Ollama must listen on the
bridge address, never 0.0.0.0: Ollama has no login, and every interface serves the whole network. The fix
also covers the host's `ollama` CLI, and types the two systemd lines as two (one line is ignored). A LAN or
public address is never put in the sentence (`BIND_ENV`). The sentence is cut at `SAID_MAX`;
`tests/api/test_providers_api.py` holds `unreachable` under it.
"""

from __future__ import annotations

__all__ = ["USUAL_BRIDGE", "DEFAULT_PORT", "CODE", "BIND_ENV", "linux_fix", "mac_fix", "unreachable"]

#: What `host.docker.internal` usually is on Docker Engine's default bridge: said as usual, never as fact, when nothing says the real one.
USUAL_BRIDGE = "172.17.0.1"
DEFAULT_PORT = 11434
#: The error code the console answers a listing with when Ollama on this machine could not be reached: the first-run steps show its sentence whole.
CODE = "ollama_unreachable"
#: Where the bridge's address is kept (`.env`, then the console's environment): set only on Docker Engine, only to the bridge's gateway.
BIND_ENV = "OPENASSIST_OLLAMA_BIND_IP"


def linux_fix(bridge: str | None = None, port: int = DEFAULT_PORT) -> str:
    """The fix on Docker Engine: the service listens on the bridge, the host's `ollama` command is pointed there, and what that exposes."""
    at = f"{bridge}:{port}" if bridge else f"<the Docker bridge address, usually {USUAL_BRIDGE}>:{port}"
    return (f"Ollama listens on 127.0.0.1, which the containers cannot reach: run sudo systemctl edit ollama, type two lines, [Service] and "
            f"Environment=OLLAMA_HOST={at}, then sudo systemctl restart ollama, and run the CLI as OLLAMA_HOST={at} ollama. "
            f"Every container on this machine can then reach Ollama; the local network cannot")


def mac_fix() -> str:
    return "start Ollama (open the app, or: ollama serve)"


def unreachable(name: str, bridge: str | None = None) -> str:
    """The console's sentence for a listing Ollama did not answer. The console cannot tell which host OS it runs on, so it says both."""
    return f"{name} could not be reached. On a Mac, start Ollama. On Linux: {linux_fix(bridge)}."
