"""Where somebody else's words live in the memory folder, and how to tell from a path.

Anything under `sources/` is not the owner's: notes a retired sync wrote there stay as they are, and a file dropped in by hand is the
same. The index derives a row's origin from that path on every build — `notes.origin` is never the only record of whose words a
note holds, so a rebuild from disk cannot turn a stranger's mail into the owner's claim.

This module imports nothing from `core` and nothing outside the standard library: the memory core must not reach the loop.
"""

from __future__ import annotations

__all__ = ["CONNECTOR_ORIGIN", "SOURCES_DIR", "is_source_path"]

#: The `notes.origin` prefix of a note that is not the owner's own. PREFIXED, so every reader can tell it from one this system wrote
#: (`store`) with a startswith rather than a list to keep current.
CONNECTOR_ORIGIN = "connector:"

#: The one directory in the memory folder that holds other people's words. Nothing a turn is handed by default reads it.
SOURCES_DIR = "sources"


def is_source_path(path: str) -> bool:
    """Lineage's rule: anything under `sources/` (case-folded; the memory folder is case-insensitive on macOS) is somebody else's
    words. The index reads this one, so a retired sync's leftovers never index as the owner's claims."""
    parts = [p for p in str(path or "").replace("\\", "/").split("/") if p]
    return bool(parts) and parts[0].casefold() == SOURCES_DIR
