"""Whether a save of a plugin's folders gives it more than it holds (rt-31: loosening asks for the owner's password, tightening never
does). Beside `postures`, which is at its size cap, and reading its row rules so the answer is the one the save would act on."""

from __future__ import annotations

from typing import Any, TYPE_CHECKING

from core.plugins.app.postures import _checked_rows, _read, _read_write

if TYPE_CHECKING:
    from core.plugins.adapters.policystore import PolicyStore

__all__ = ["files_widen", "files_loosened"]


def files_widen(store: PolicyStore, name: str, rows: Any) -> bool:
    """Would saving `rows` as the plugin's folders give it more than it has: a folder it does not hold, or a path newly read-write? A save that
    only takes folders back or narrows a mode does not (rt-31: loosening asks for the password, tightening never does). Rows that break a rule
    answer the same `Refusal` the save would."""
    plugin = _read(store, name)
    settings = _checked_rows(name, plugin, rows)
    kept = {(folder.path, folder.host_dir) for folder in plugin.settings.files}
    added = any((folder.path, folder.host_dir) not in kept for folder in settings.files)
    return added or bool(_read_write(plugin.spec, settings) - _read_write(plugin.spec, plugin.settings))


def files_loosened(store: PolicyStore, name: str, rows: Any) -> list[tuple[str, bool]]:
    """What `files_widen` finds, by folder: `(host_dir, read-write)` for each folder the save adds or makes read-write, and none the
    plugin already holds as it is. Rows that break a rule answer the same `Refusal` the save would."""
    plugin = _read(store, name)
    settings = _checked_rows(name, plugin, rows)
    kept = {(folder.path, folder.host_dir) for folder in plugin.settings.files}
    writes = _read_write(plugin.spec, settings)
    widened = writes - _read_write(plugin.spec, plugin.settings)
    return [(folder.host_dir, folder.path in writes) for folder in settings.files
            if (folder.path, folder.host_dir) not in kept or folder.path in widened]
