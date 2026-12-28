"""Skills — what a skill IS and the four-condition gate it passes (`registry.py`).

A skill is a stranger's bundle of instructions admitted behind a content-hash verdict,
named in `config/policy.json`'s `skills` list. Does not own a how-to, this machine's own
deterministic record of a run that worked — that is memory's, written with an undo, never
behind this gate. Import-free on purpose: consumers import the submodule by full path.
"""

from __future__ import annotations

__all__ = ["backfill", "bundled", "draft", "frontmatter", "grants", "learn", "learned", "registry"]
