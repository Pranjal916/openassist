"""The console's start-up migration of installed plugins to the rule that a server's read-only label counts only where the checked list vouches
(`effects.direction`): every read sealed for a plugin that did not come from the checked list is rewritten a write in its pinned spec, the spec
re-sealed, and the three files written again with the settings it had, so every posture is kept.

Only the checked list may seal a read for a rule of its own (`block.parse`), so every read of another origin is a label's. Idempotent: a store
with none writes nothing. A plugin whose files are off is left as it is; one that changed under the write is told and left for the next start.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Callable
from typing import TYPE_CHECKING

from core.plugins.domain import origin
from core.plugins.domain.canonical import seal
from core.plugins.domain.workload_spec import Direction
from core.plugins.ports import ConflictError

if TYPE_CHECKING:
    from core.plugins.adapters.policystore import PolicyStore

__all__ = ["migrate"]


def migrate(store: PolicyStore, say: Callable[[str], None]) -> tuple[str, ...]:
    """The plugins whose label-only reads were rewritten as writes, sorted; `say` gets a line for each, and for each that could not be."""
    done = []
    for name in store.names():
        held = store.read(name)
        if held is None or held.spec.directions is None or origin.recorded(held.spec.origin, name).checked:
            continue
        reads = sorted(tool for tool, how in held.spec.directions if how is Direction.READ)
        if not reads:
            continue
        directions = tuple((tool, Direction.WRITE if how is Direction.READ else how) for tool, how in held.spec.directions)
        try:
            store.install(seal(dataclasses.replace(held.spec, directions=directions)), held.tools, held.settings, rev=held.rev)
        except (ConflictError, ValueError, OSError) as exc:
            say(f"plugins: {name}'s read-only tools ({', '.join(reads)}) were not rewritten as writes: {type(exc).__name__}: {exc}")
            continue
        done.append(name)
        say(f"plugins: {name} came from outside the checked list, so the tools only its server calls read-only ({', '.join(reads)}) are writes now; "
            "every position is kept")
    return tuple(done)
