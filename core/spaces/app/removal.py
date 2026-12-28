"""Removing a space: the space and its watch results go; the memory area it named stays, as do the plugins it
suggested. The answer is the plugin pages' removal lines (`{kind, name?, says}`).
"""

from __future__ import annotations

from typing import Any

from core.spaces.ports import Layouts, Spaces, StoreError

__all__ = ["remove"]


def remove(store: Spaces, layouts: Layouts, name: str) -> dict[str, Any] | None:
    """What removing the space did, or `None` when none by that name is installed. `StoreError` when the store cannot be read or written.
    The owner's seal on its area is read BEFORE the removal, which takes the layout with it; the store keeps the seal (`Spaces.remove`) and the line says which it is."""
    found = next((item for item in store.installed() if item.space.name == name), None)
    if found is None:
        return None
    try:
        layout = layouts.of(name)
    except StoreError:                         # the removal does not wait on a layout that will not read: the store keeps the seal by its own column, and the line says no more than it knows
        says = f"Its notes in the {found.space.area} memory area."
    else:
        says = (f"Its notes in the {found.space.area} memory area, which stays sealed until you open it on the Memory tab."
                if layout is not None and layout.sealed else
                f"Its notes in the {found.space.area} memory area, which any chat can read once the space is gone.")
    if not store.remove(name):
        return None
    stays = [{"kind": "memory", "says": says}]
    if found.space.files:
        # With the last space gone nothing reads or clears the index, so the line says what is left.
        stays.append({"kind": "files", "says": "The text of the files it indexed, in this machine's file index. Removing the space does not clear it."})
    return {"removed": True, "name": name, "goes": [{"kind": "space", "name": name, "says": f"The space {found.space.title}."}], "stays": stays}
