"""The space templates the build ships: `config/spaces/templates/*.json`, each parsed closed. A missing,
unreadable or partial file is `StoreError`, never fewer templates; a refusal names the file and the defect,
never a value."""

from __future__ import annotations

import json
from collections.abc import Mapping
from pathlib import Path

from core import datadir, lab as lab_file
from core.spaces.domain.templates import Template, parse_template
from core.spaces.ports import StoreError

__all__ = ["load", "path"]


def path() -> Path:
    return datadir.shipped_root() / "config" / "spaces" / "templates"


def _opened(raw: object, links: Mapping[str, str]) -> object:
    """The template with the configured address where a linked app's button opens (`core/lab.py` `links`, by block id): the build ships a placeholder name for it."""
    blocks = raw.get("space", {}).get("blocks", []) if isinstance(raw, dict) and isinstance(raw.get("space"), dict) else []
    for block in blocks:
        if isinstance(block, dict) and isinstance(block.get("app"), dict) and block.get("id") in links:
            block["app"] = {**block["app"], "open": links[block["id"]]}
    return raw


def load(folder: Path | None = None, lab: lab_file.Lab | None = None) -> dict[str, Template]:
    """Every template by id, in the order each says (`order`, then its id), with the addresses from `lab` (by default the file `OPENASSIST_LAB_FILE` names)."""
    found: dict[str, Template] = {}
    try:
        links = (lab if lab is not None else lab_file.read()).links
        for file in sorted((folder or path()).glob("*.json")):
            try:
                template = parse_template(_opened(json.loads(file.read_text(encoding="utf-8")), links))
            except (ValueError, RecursionError) as exc:
                raise StoreError(f"the space template {file.name} is not whole ({exc if isinstance(exc, ValueError) else type(exc).__name__})") from None
            if template.id != file.stem or template.id in found:
                raise StoreError(f"the space template {file.name} is not named as its id is")
            found[template.id] = template
    except (OSError, ValueError) as exc:
        raise StoreError(f"the space templates could not be read ({exc if isinstance(exc, ValueError) else type(exc).__name__})") from None
    return dict(sorted(found.items(), key=lambda one: (one[1].order, one[0])))
