"""Activity — one answer to "what is happening, and what does it want from me?"

Every item carries **`next`: the act a human must take**, or nothing — never a row that
looks finished while actually unapplied. **Flat and heterogeneous**: a run, a job, an
ingest, an approval and a proposal share only the envelope. **Never writes** — `stalled` is
derived at read time, never stamped. `.model` is the shared shapes, `.counts` the badges,
`.queue` approvals/proposals, `.operations` runs/jobs, `.feed` assembles `snapshot()`. Does
not own the reaper or run-state vocabulary it reads (`core.agent.loop.reap`, `core.runs.states`).
"""

from __future__ import annotations

from core.runs.states import RUN_STATES, run_state, run_state_counts

from .counts import counts
from .feed import snapshot
from .model import Item, Next, STATE_ORDER
from .operations import unacked_siblings

# Redundant alias: a test reaches this private helper straight off this package
# (`core.views.surfaces.activity._line`), the same way it could when it was a module-level name
# in the flat file. The `as name` spelling is what tells a linter
# the re-export is deliberate rather than dead.
from .model import _line as _line

__all__ = ["Item", "Next", "counts", "snapshot", "STATE_ORDER", "RUN_STATES", "run_state",
           "run_state_counts", "unacked_siblings"]
