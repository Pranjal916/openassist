"""A checked catalog laid out the way `config/plugins/checked/` is: one file per entry, named after it."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from core.workload.catalog import SPACES


def lay(directory: Path, *entries: Any, spaces: list[Any] | None = None) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    for old in directory.glob("*.json"):
        old.unlink()
    for i, entry in enumerate(entries):
        name = entry.get("name") if isinstance(entry, dict) else None
        stem = name if isinstance(name, str) and name and "/" not in name and not name.startswith((".", "_")) else f"entry-{i}"
        file = directory / f"{stem}.json"
        if file.exists():
            file = directory / f"{stem}-{i}.json"
        file.write_text(json.dumps(entry, indent=2) + "\n", encoding="utf-8")
    if spaces is not None:
        (directory / SPACES).write_text(json.dumps(spaces, indent=2) + "\n", encoding="utf-8")
    return directory


def shipped() -> list[dict[str, Any]]:
    """The shipped entries, as written, in the order the reader takes them."""
    from core.workload import catalog

    return catalog.read()["plugins"]
