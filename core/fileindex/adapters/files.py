"""The Files plugin's read tools behind `ports.Files`, and the plugin's folders behind `ports.Folders`.

A tool is called only as `core.plugins.ports.Reads` calls a space's watch rule (this package names the part it uses, `ports.PluginReads`): the sentinel decides each call, the tool is a read at Allow or it is not called, and the answer
is struck of secrets before it is read here. What comes back is a stranger's text and is parsed by `domain/parse.py`, never followed.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from core.fileindex.domain import parse
from core.fileindex.domain.model import LIST_TOOL, READ_TOOL, Folder
from core.fileindex.ports import Listing, PluginReads, ReadAnswer, Reading

__all__ = ["PluginFiles"]


class PluginFiles:
    def __init__(self, plugin: str, reads: PluginReads) -> None:
        self._plugin, self._reads = plugin, reads

    def standing(self, tool: str) -> str:
        now = self._reads.standing(self._plugin, tool)
        return "" if now.on else (now.says or f"{tool} cannot be read now.")

    def _read(self, tool: str, args: dict[str, Any]) -> ReadAnswer:
        return self._reads.read(self._plugin, tool, args, on_behalf=f"fileindex:{tool}")

    def tree(self, room_path: str, patterns: Sequence[str]) -> Listing:
        got = self._read(LIST_TOOL, {"path": room_path, "excludePatterns": [f"**/{p}" if "/" not in p else p for p in patterns]})
        if got.data is None:
            return Listing(None, got.says or f"{LIST_TOOL} answered nothing.")
        files, says = parse.tree(got.data, tuple(patterns))
        return Listing(None, says) if says else Listing(tuple(files))

    def read(self, paths: Sequence[str]) -> Reading:
        got = self._read(READ_TOOL, {"paths": list(paths)})
        if got.data is None:
            return Reading(None, got.says or f"{READ_TOOL} answered nothing.")
        text = parse.payload_text(got.data)
        if text is None:
            return Reading(None, f"{READ_TOOL} answered in a shape the index cannot read.")
        return Reading(parse.texts(text, list(paths)))


def given(settings_files: Sequence[Any], plugin: str) -> tuple[Folder, ...]:
    """The folders of a plugin's settings rows (`path`, `host_dir`, `mode`), as the index knows them. A row with no mode is the widest the plugin declared, which the index reads
    as read-write only for display; it only ever reads."""
    return tuple(Folder(plugin, row.path, row.host_dir, row.mode.value if row.mode else "rw") for row in settings_files)

