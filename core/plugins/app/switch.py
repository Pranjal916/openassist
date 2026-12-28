"""The plugin's On/Off switch, the one write that remembers (`switch_off`, `switch_on`).

Off writes every tool `off`, which the sentinel already enforces, and keeps where each stood in the console's own copy (`PolicyStore.keep_postures`);
the settings file holds exactly the keys the sentinel reads. On puts the tools that are Off back where the copy says: an Allow comes back as an Allow
only on the owner's password (the route asks for it, as for any tool taken off Off), a tool an update removed is dropped, and a tool the copy never
knew stays as it is. With no copy every Off tool returns at Ask.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING

from core.plugins.app.postures import TRIES, Refusal, _conflict, _landed, _read, _record, _unsaved
from core.plugins.domain.settings import Posture, Settings
from core.plugins.domain.stored import Plugin

if TYPE_CHECKING:
    from collections.abc import Mapping

    from core.plugins.adapters.policystore import PolicyStore
    from core.plugins.ports import Changes

__all__ = ["held_off", "restored_by_on", "switch_off", "switch_on"]


def _on(plugin: Plugin) -> bool:
    """Whether any tool of the plugin is on: the plugin is Off when none is, however it came to be."""
    return any(posture is not Posture.OFF for _, posture in plugin.settings.tools)


def _restored(plugin: Plugin, kept: Mapping[str, Posture] | None) -> dict[str, Posture]:
    """Where the plugin's Off tools go when it is switched on, and only those that move: each to where `kept` says it stood, an Allow its entry no longer
    lets be one at Ask, a tool the copy does not know where it is, and a tool the list holds Off where it is. With no copy every one returns at Ask. A
    plugin with a tool on already is on, and moves nothing."""
    if _on(plugin):
        return {}
    held, off_only, ask_only = dict(plugin.settings.tools), set(plugin.spec.off_only or ()), set(plugin.spec.ask_only or ())
    back: dict[str, Posture] = {}
    for tool in held:
        if tool in off_only:
            continue
        was = Posture.ASK if kept is None else kept.get(tool, Posture.OFF)
        if was is Posture.ALLOW and tool in ask_only:
            was = Posture.ASK
        if was is not Posture.OFF:
            back[tool] = was
    return back


def restored_by_on(store: PolicyStore, name: str) -> dict[str, Posture]:
    """What switching `name` on would put back, read and written nowhere: the route asks the owner's password when this is not empty."""
    plugin = _read(store, name)
    return _restored(plugin, store.kept_postures(name))


def _switch_line(on: bool, moved: Mapping[str, Posture], *, kept: bool) -> str:
    """The line of the plugin's activity for the switch, in the words `_group_line` uses."""
    one = len(moved) == 1
    many = f"{len(moved)} tool{'' if one else 's'}"
    if not on:
        return f"You switched it off: {many} that {'was' if one else 'were'} on {'is' if one else 'are'} Off now."
    return f"You switched it on: {many} back " + ("where they stood." if kept else "on, at Ask.")


def switch_off(store: PolicyStore, changes: Changes, name: str) -> dict[str, Posture]:
    """Turn every tool of the plugin Off in one rename, after keeping where each stood for `switch_on`; the tools that moved, none if all were Off.

    Logs one line before the rename. `Refusal` `not_kept` when the copy could not be written: nothing is switched off then, since an Off the owner
    could not turn back on as it was is the owner's to decide."""
    for _ in range(TRIES):
        plugin = _read(store, name)
        held = dict(plugin.settings.tools)
        moved = {tool: Posture.OFF for tool, posture in held.items() if posture is not Posture.OFF}
        if not moved:
            return {}
        lines = [_switch_line(False, moved, kept=True)]
        _record(changes, name, lines)
        try:
            store.keep_postures(name, held)
        except OSError as exc:
            raise Refusal("state", "not_kept", f"Nothing was switched off: where each tool stood could not be kept ({type(exc).__name__}), and it could not be put back.") from None
        if _landed(store, changes, name, plugin, dataclasses.replace(plugin.settings, tools=tuple(sorted({**held, **moved}.items()))), lines):
            return moved
        _unsaved(changes, name, lines)
    store.forget_postures(name)              # nothing was switched off, so the copy made for it is not one to put back
    raise _conflict()


def switch_on(store: PolicyStore, changes: Changes, name: str) -> dict[str, Posture]:
    """Put the plugin's Off tools back where `switch_off` found them (`_restored`) in one rename, and drop the copy; the tools that moved.

    Never asks anything: that the owner's password was proved for this is the route's (`restored_by_on` says whether it must be). A plugin that is on already
    moves nothing."""
    for _ in range(TRIES):
        plugin = _read(store, name)
        kept = store.kept_postures(name)
        back = _restored(plugin, kept)
        if not back:
            return {}
        lines = [_switch_line(True, back, kept=kept is not None)]
        _record(changes, name, lines)
        if _landed(store, changes, name, plugin, dataclasses.replace(plugin.settings, tools=tuple(sorted({**dict(plugin.settings.tools), **back}.items()))), lines):
            store.forget_postures(name)
            return back
        _unsaved(changes, name, lines)
    raise _conflict()


def held_off(store: PolicyStore, name: str, old: Settings, new: Settings) -> tuple[Settings, dict[str, Posture] | None]:
    """The settings an update of a plugin that is switched Off lands, and the copy to keep for it, so Off holds across the update.

    A plugin is switched Off while the store holds its copy (`switch_off`) and none of its tools is on. Each tool that was Off, or is new, and that `new` (what the
    update carried) would turn on lands Off, and its posture goes into the copy, so switching the plugin on gives it that start. A tool the update removed is dropped
    from the copy. `None` for the copy when the plugin is not switched Off: `new` stands as it is."""
    kept, before = store.kept_postures(name), dict(old.tools)
    if kept is None or any(posture is not Posture.OFF for posture in before.values()):
        return new, None
    landed, copy = {}, {tool: posture for tool, posture in kept.items() if tool in dict(new.tools)}
    for tool, posture in new.tools:
        held = before.get(tool, Posture.OFF) is Posture.OFF and posture is not Posture.OFF
        landed[tool] = Posture.OFF if held else posture
        if held:
            copy[tool] = posture
    return dataclasses.replace(new, tools=tuple(sorted(landed.items()))), copy
