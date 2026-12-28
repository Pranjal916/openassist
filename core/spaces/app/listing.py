"""What `GET /spaces` and `GET /spaces/{name}` say of an installed space, composed field by field so a field
added to the manifest reaches no page by being stored. Blocks and watch rules are `app/blocks.py`'s."""

from __future__ import annotations

from typing import Any

from core.spaces.app.layout import shown
from core.spaces.ports import Installed, Layout, Layouts, Spaces

__all__ = ["row", "rows"]


def row(item: Installed, layout: Layout | None = None) -> dict[str, Any]:
    space = item.space
    mine = layout or Layout()
    kept = shown(mine, space.title)
    return {"name": space.name, "title": kept["effective"], "manifest_title": space.title, "icon": space.icon, "hue": space.hue or None,
            "template": space.template or None, "files": space.files or None, "plugins": list(space.plugins), "memory": {"area": space.area, "sealed": kept["sealed"]}, "asks": list(space.asks),
            "layout": {"hide": kept["hide"], "title": kept["title"]}, "source": item.source, "installed_at": item.at_ms}


def rows(store: Spaces, layouts: Layouts) -> list[dict[str, Any]]:
    kept = layouts.all()
    return [row(item, kept.get(item.space.name)) for item in store.installed()]
