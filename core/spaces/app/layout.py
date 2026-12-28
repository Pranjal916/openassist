"""`PUT /spaces/{name}/layout`: a patch over the kept layout, so a page that read nothing cannot erase it.

`hide` replaces the hidden blocks (each a block of this space, or `asks:`), `title` the name (`null` or ""
restores the manifest's; one printable line of 1-40 characters), `sealed` whether only the space's chats read
its area. A refusal is a `ValueError` naming the field, never the value.
"""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from core.spaces.domain.manifest import TITLE_CHARS, Space
from core.spaces.ports import Installed, Layout, Layouts

__all__ = ["ASKS", "patch", "prune", "shown"]

#: The hide-list's word for the quick asks: a block id is `[a-z0-9-]`, so this is never one.
ASKS = "asks:"
MAX_HIDE = 32


def patch(item: Installed, layouts: Layouts, body: object) -> Layout:
    """The layout kept after `body` is applied to the space's last one. `ValueError` when the body is not a patch; `StoreError` from the store."""
    if not isinstance(body, Mapping) or not body or (unknown := [str(k) for k in body if k not in ("hide", "title", "sealed")]):
        raise ValueError("layout: an object with hide, title, sealed or any of them" if not isinstance(body, Mapping) or not body else f"layout: unknown {ascii(unknown)[:120]}")
    last = layouts.of(item.space.name) or Layout()
    hide, title, sealed = last.hide, last.title, last.sealed
    if "hide" in body:
        raw = body["hide"]
        known = {b.id for b in item.space.blocks} | {ASKS}
        if not isinstance(raw, list) or len(raw) > MAX_HIDE or not all(isinstance(i, str) for i in raw):
            raise ValueError(f"layout.hide: a list of at most {MAX_HIDE} widget ids")
        if any(i not in known for i in raw):
            raise ValueError("layout.hide: names a widget this space has not")
        hide = tuple(dict.fromkeys(raw))
    if "title" in body:
        raw_title = body["title"]
        if raw_title is None or (isinstance(raw_title, str) and raw_title.strip() in ("", item.space.title)):
            title = ""
        elif isinstance(raw_title, str) and 0 < len(raw_title.strip()) <= TITLE_CHARS and raw_title.strip().isprintable():
            title = raw_title.strip()
        else:
            raise ValueError(f"layout.title: one printable line of 1 to {TITLE_CHARS} characters")
    if "sealed" in body:
        if not isinstance(body["sealed"], bool):
            raise ValueError("layout.sealed: true or false")
        sealed = body["sealed"]
    kept = Layout(hide, title, sealed)
    layouts.keep(item.space.name, kept)
    return kept


def prune(space: Space, layouts: Layouts) -> None:
    """Forget a hidden block the space no longer has, so a later `hide` that repeats the list the page read is not refused for naming it. `StoreError` from the store."""
    last = layouts.of(space.name)
    if last is None:
        return
    known = {b.id for b in space.blocks} | {ASKS}
    hide = tuple(i for i in last.hide if i in known)
    if hide != last.hide:
        layouts.keep(space.name, Layout(hide, last.title, last.sealed))


def shown(layout: Layout, manifest_title: str) -> dict[str, Any]:
    """What the wire says of a space's layout: the hidden blocks, the name the owner gave (or `null`), the title that is in force and whether its memory
    area is sealed."""
    return {"hide": list(layout.hide), "title": layout.title or None, "effective": layout.title or manifest_title, "sealed": layout.sealed}
