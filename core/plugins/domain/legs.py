"""The legs of the lethal trifecta a tool has, as a card and a plugin's page show them.

*private*: a secret or a folder. *untrusted*: a read tool of a hosted plugin. *exfil*: every tool of a hosted plugin;
a label never lowers it. A host is a name in `egress` or `lan` (an owner-network device can carry a note out too),
but `lan` is never asked of the public allowlist.
"""

from __future__ import annotations

from core.plugins.domain.workload_spec import Direction, WorkloadSpec

__all__ = ["hosted", "legs"]


def hosted(spec: WorkloadSpec) -> bool:
    """Whether the plugin's room reaches a host: a public one it names, or one of the owner's own network its `lan` pins."""
    return bool(spec.egress or spec.lan)


def legs(spec: WorkloadSpec, direction: Direction) -> dict[str, bool]:
    return {"private": bool(spec.secrets or (spec.capabilities and spec.capabilities.files)),
            "untrusted": hosted(spec) and direction is Direction.READ, "exfil": hosted(spec)}
