"""Plugins: what an installed workload declares it may do (`domain.workload_spec`, the dataclass mirror of
`contracts/workload-spec.schema.json`), and how an MCP plugin's spec is derived, shown to the owner as a
card and stored once accepted (`app`, `adapters`). Strictly typed and linted
(`tests/architecture/strict_packages.json`).
"""

__all__ = ["accepted", "adapters", "app", "connectors", "domain", "ports"]
