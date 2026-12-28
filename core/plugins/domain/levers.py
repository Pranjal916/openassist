"""The class levers a plugin tool answers to (`docs/specs/plugins.md`), held for the plugin page's `refused_by`.

A tool answers to the lever of its direction (a write to `write`, a send to `send`, a read to none), and a tool of a plugin with a host
(a public one in `egress` or one of the owner's own network in `lan`, `legs.hosted`) that is not a read answers to `send` as well, since any argument can leave through the host. The sentinel holds the same table
(`pluginLevers`, `gateway/internal/policy/pluginrule.go`). The console image ships `core/` only, so neither reads a file of the other at
run time: `gateway/testdata/plugin-levers.json` is what both are pinned to (`tests/contract/test_plugin_levers.py`, `pluginrule_test.go`).
"""

from __future__ import annotations

from collections.abc import Collection

from core.plugins.domain.workload_spec import Direction

__all__ = ["levers_of", "refused_by"]

#: (direction, the plugin has a host, the levers in the order they are asked).
_ROWS: tuple[tuple[Direction, bool, tuple[str, ...]], ...] = (
    (Direction.READ, True, ()), (Direction.READ, False, ()),
    (Direction.WRITE, True, ("write", "send")), (Direction.WRITE, False, ("write",)),
    (Direction.SEND, True, ("send",)), (Direction.SEND, False, ("send",)),
)


def levers_of(direction: Direction, hosted: bool) -> tuple[str, ...]:
    return next(levers for how, has_host, levers in _ROWS if (how, has_host) == (direction, hosted))


def refused_by(direction: Direction, hosted: bool, denied: Collection[str]) -> str | None:
    """The first lever the tool answers to that the owner set to deny: a refusal whatever the tool's own position."""
    return next((lever for lever in levers_of(direction, hosted) if lever in denied), None)
