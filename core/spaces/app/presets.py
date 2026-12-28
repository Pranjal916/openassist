"""`GET /spaces/presets` and `POST /spaces/presets/{id}`: the Welcome use-case step and Settings › Setup.

Choosing installs and removes nothing: it asks for each missing space as `POST /spaces` does, and each waits
on its own install card and tap. Choosing the same preset again changes nothing.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping
from typing import Any

from core.spaces.app import draft as drafting
from core.spaces.domain.manifest import Entry
from core.spaces.ports import Drafts, Presets, Spaces, Templates

__all__ = ["layout", "listing", "choose"]


def _held(store: Spaces) -> set[str]:
    """The templates (by their name) the owner holds a space of."""
    return {item.space.template for item in store.installed() if item.space.template}


def layout(titles: list[str]) -> str:
    """The line under a preset: Today, and the spaces it brings."""
    return f"Today + {', '.join(titles)}" if titles else "Today, nothing connected"


def listing(presets: Presets, templates: Templates, store: Spaces) -> list[dict[str, Any]]:
    """Every preset, with the spaces it brings (by the title a new one has) and whether the owner holds each already."""
    made, held = templates.all(), _held(store)
    rows = []
    for preset in presets.all().values():
        titles = [made[tid].space.title for tid in preset.spaces]
        spaces = [{"template": tid, "title": title, "held": made[tid].name in held} for tid, title in zip(preset.spaces, titles, strict=True)]
        rows.append({**preset.to_dict(), "spaces": spaces, "layout": layout(titles)})
    return rows


def choose(preset_id: str, presets: Presets, templates: Templates, drafts: Drafts, store: Spaces, plugins: Collection[str], listed: Mapping[str, Entry],
           now_ms: int, since_ms: int) -> list[dict[str, str]]:
    """The spaces still to start for `preset_id`: each `{template, name, title, source}`. `ValueError` with the owner's sentence when no such preset is shipped."""
    chosen = presets.all().get(preset_id)
    if chosen is None:
        raise ValueError("preset: not one of the presets there are")
    made, held = templates.all(), _held(store)
    asked = {d.template: d for d in drafts.live(since_ms)}
    out = []
    for tid in chosen.spaces:
        if made[tid].name in held:
            continue
        found = asked.get(tid) or drafting.ask({"template": tid}, templates, drafts, store, plugins, listed, now_ms, since_ms)
        out.append({"template": tid, "name": found.name, "title": found.title, "source": f"checked:{found.name}"})
    return out
