"""The presets the build ships: `config/spaces/presets/*.json`, each parsed closed and its spaces checked
against the templates. A missing, unreadable or partial file is `StoreError`, never fewer presets; a refusal
names the file and the defect, never a value."""

from __future__ import annotations

import json
from pathlib import Path

from core import datadir
from core.spaces.domain.presets import Preset, parse_preset
from core.spaces.domain.templates import Template
from core.spaces.ports import StoreError

__all__ = ["load", "path"]


def path() -> Path:
    return datadir.shipped_root() / "config" / "spaces" / "presets"


def load(templates: dict[str, Template], folder: Path | None = None) -> dict[str, Preset]:
    """Every preset by id, in the order each says (`order`, then its id). A space a preset names that no template is called is a defect of the file."""
    found: dict[str, Preset] = {}
    try:
        for file in sorted((folder or path()).glob("*.json")):
            try:
                preset = parse_preset(json.loads(file.read_text(encoding="utf-8")))
            except (ValueError, RecursionError) as exc:
                raise StoreError(f"the preset {file.name} is not whole ({exc if isinstance(exc, ValueError) else type(exc).__name__})") from None
            if preset.id != file.stem or preset.id in found:
                raise StoreError(f"the preset {file.name} is not named as its id is")
            if unknown := [s for s in preset.spaces if s not in templates]:
                raise StoreError(f"the preset {file.name} names a space template there is not ({unknown[0]})")
            found[preset.id] = preset
    except OSError as exc:
        raise StoreError(f"the presets could not be read ({type(exc).__name__})") from None
    return dict(sorted(found.items(), key=lambda one: (one[1].order, one[0])))
