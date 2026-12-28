"""The hand-turned levers: the routing dial, the role resolver, and compaction's thresholds.

Owns `routing.json`, its overlay, and who answers for a role; model clients, runs and spenders only read here.
"""

__all__ = ["compaction", "fence", "roles", "routing", "wire"]
