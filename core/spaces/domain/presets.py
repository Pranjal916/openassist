"""A first-run preset (the Welcome use-case step): the spaces to ask for and the plugins to suggest.

Data the build ships, parsed closed. It installs nothing: each space and pick waits on its own card and tap.
Its `layout` line is worked out from the spaces it names, so words and spaces agree.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from core.spaces.domain.manifest import ICON, NAME, SOURCE, TITLE_CHARS, _line, _list
from core.util.fields import exact as _exact, text as _text

__all__ = ["Preset", "parse_preset"]

BLURB_CHARS, MAX_SPACES, MAX_PICKS, MAX_ORDER = 140, 4, 8, 99
#: A pick is a name on the checked list: a preset suggests nothing the owner cannot read before it is installed.
CHECKED = r"checked:[a-z0-9][a-z0-9-]{0,63}"


@dataclass(frozen=True)
class Preset:
    id: str
    name: str
    icon: str
    blurb: str
    #: Template ids, in the order the preset's Today lists them.
    spaces: tuple[str, ...]
    #: Sources (`checked:<name>`) ticked in the connect step, and only when the checked list holds them.
    picks: tuple[str, ...]
    order: int

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "name": self.name, "icon": self.icon, "blurb": self.blurb, "spaces": list(self.spaces), "picks": list(self.picks)}


def parse_preset(raw: object) -> Preset:
    """The preset `raw` describes, or a `ValueError` naming the field it refused and never its value."""
    body = _exact(raw, ("id", "name", "icon", "blurb", "spaces", "picks", "order"), "preset")
    order = body["order"]
    if isinstance(order, bool) or not isinstance(order, int) or not 1 <= order <= MAX_ORDER:
        raise ValueError(f"preset.order: not a whole number from 1 to {MAX_ORDER}")
    spaces = tuple(_text(s, NAME, "preset.spaces") for s in _list(body["spaces"], "preset.spaces", MAX_SPACES))
    picks = tuple(_text(s, CHECKED, "preset.picks") for s in _list(body["picks"], "preset.picks", MAX_PICKS))
    if len(set(spaces)) != len(spaces) or len(set(picks)) != len(picks):
        raise ValueError("preset: a space or a pick named twice")
    for source in picks:
        _text(source, SOURCE, "preset.picks")
    return Preset(_text(body["id"], NAME, "preset.id"), _line(body["name"], TITLE_CHARS, "preset.name"), _text(body["icon"], ICON, "preset.icon"),
                  _line(body["blurb"], BLURB_CHARS, "preset.blurb"), spaces, picks, order)
