"""What an update changes of a plugin's reach, and what of the owner's settings it keeps.

`grown` lists, one templated line each, what the new pin can do that the accepted spec could not: a host (or an
owner-network host or address change), a scope or service, a secret, a folder or write access, memory, a non-read
tool (new or redirected), a higher tier, or fewer arguments an Ask card must show. Empty means no card.

`carried` is the settings written: positions kept unless a tool's direction changed; overrides kept; folders kept
for paths still declared, no wider than the new ceiling; a path turned slot becomes the slot's first folder.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Sequence

from core.plugins.domain import slots
from core.plugins.domain.effects import Effect
from core.plugins.domain.scopewords import use_line
from core.plugins.domain.secret import Secret, SecretKind
from core.plugins.domain.settings import Folder, Posture, Settings
from core.plugins.domain.slots import MANY_MAX
from core.plugins.domain.workload_spec import Direction, FsMode, MemoryAccess, Tier, WorkloadSpec
from core.workload.lan import Lan, colon

__all__ = ["carried", "grown"]


#: Each enum's members in declared order, widest last.
_DIRECTION, _MEMORY, _TIER = ({member: place for place, member in enumerate(kind)} for kind in (Direction, MemoryAccess, Tier))


def _rows(spec: WorkloadSpec) -> tuple[Secret, ...]:
    """The secrets a spec lays out; an older spec's `secret_names` are each a token."""
    return spec.secrets if spec.secrets is not None else tuple(Secret(name, SecretKind.TOKEN) for name in spec.secret_names)


def _secrets(old: WorkloadSpec, new: WorkloadSpec) -> list[str]:
    before = {row.name: row for row in _rows(old)}
    out = []
    for row in _rows(new):
        was = before.get(row.name)
        if was is not None and (was.kind, was.service) == (row.kind, row.service):
            if added := [scope for scope in row.scopes if scope not in was.scopes]:
                out.append(use_line(row.service, added, as_well=True))
        elif row.kind is SecretKind.OAUTH:
            out.append(use_line(row.service, row.scopes))
        else:
            out.append(f"hold the secret {row.name}")
    return out


def _folders(old: WorkloadSpec, new: WorkloadSpec) -> list[str]:
    before = {f.path: f for f in old.capabilities.files} if old.capabilities else {}
    out = []
    for folder in new.capabilities.files if new.capabilities else ():
        was, verb = before.get(folder.path), "read" if folder.mode is FsMode.RO else "read and write"
        if folder.many and (was is None or not was.many):
            out.append(f"{verb} every file in each of up to {MANY_MAX} folders you add, shown to it under {folder.path}")
        elif was is None:
            out.append(f"{verb} a folder you pick, shown to it as {folder.path}")
        elif was.mode is FsMode.RO and folder.mode is FsMode.RW:
            out.append(f"write to the {'folders you add under' if folder.many else 'folder you pick for'} {folder.path}, which it could only read")
    return out


def _trust(row: Lan) -> str:
    """What a row's host is trusted by, for a card: the one certificate pinned, or every certificate a CA issued, each with its fingerprint; nothing for a row with no certificate to check."""
    if row.pin:
        return f"the one certificate with fingerprint {colon(row.pin)}"
    return f"any certificate issued by the CA with fingerprint {colon(row.ca_pin)}" if row.ca else "no certificate"


def _lan(old: WorkloadSpec, new: WorkloadSpec) -> list[str]:
    """An owner-network host that is new or moved, or trusted by another certificate, is a new tap, said with both fingerprints."""
    before = {row.host: row for row in old.lan}
    out = []
    for row in new.lan:
        was = before.get(row.host)
        if was == row:
            continue
        if was is None or (was.address, was.port, was.scheme) != (row.address, row.port, row.scheme):
            out.append(f"reach {row.host} on your own network at {row.address} port {row.port}" + (", unencrypted" if row.scheme == "http" else ""))
        if was is not None and _trust(was) != _trust(row):
            out.append(f"trust {row.host} by {_trust(row)}, where it trusted {_trust(was)}")
    return out


def _tools(old: WorkloadSpec, new: WorkloadSpec) -> list[str]:
    before = dict(old.directions or ())
    out = []
    for name, how in new.directions or ():
        if name not in before and how is not Direction.READ:
            out.append(f"offer a new {how.value} tool, {name}")
        elif name in before and how is not before[name]:
            out.append(f"{name} is now a {how.value} tool, and was a {before[name].value}")
    return out


def _requires(old: WorkloadSpec, new: WorkloadSpec) -> list[str]:
    """Arguments an Ask call of a kept tool no longer has to show: a dropped requirement the sentinel enforced (`pluginrule.go`)."""
    offered, after = {name for name, _ in new.directions or ()}, dict(new.card_requires or ())
    out = []
    for tool, arguments in old.card_requires or ():
        if tool in offered and (dropped := [argument for argument in arguments if argument not in after.get(tool, ())]):
            out.append(f"ask you about {tool} without showing {', '.join(dropped)}")
    return out


def _ask_only(old: WorkloadSpec, new: WorkloadSpec) -> list[str]:
    """A tool the old spec held at Ask for good (`ask_only`) that the new one still offers without that: the owner could not set it to Allow before and now can."""
    offered, after = {name for name, _ in new.directions or ()}, set(new.ask_only or ())
    return [f"let you set {tool} to Allow, which it did not" for tool in old.ask_only or () if tool in offered and tool not in after]


def _off_only(old: WorkloadSpec, new: WorkloadSpec) -> list[str]:
    """A tool the old spec held Off for good (`off_only`) that the new one still offers without that: the owner could not turn it on before and now can."""
    offered, after = {name for name, _ in new.directions or ()}, set(new.off_only or ())
    return [f"let you turn on {tool}, which it held off" for tool in old.off_only or () if tool in offered and tool not in after]


def grown(old: WorkloadSpec, new: WorkloadSpec) -> tuple[str, ...]:
    """The lines of what `new` can do that `old` could not, in the order a card prints them; empty when nothing grew."""
    out = []
    if hosts := [host for host in new.egress if host not in old.egress]:
        out.append(f"reach {', '.join(hosts)}")
    out += _lan(old, new)
    out += _secrets(old, new)
    out += _folders(old, new)
    memory = new.capabilities.memory if new.capabilities else MemoryAccess.NONE
    if _MEMORY[memory] > _MEMORY[old.capabilities.memory if old.capabilities else MemoryAccess.NONE]:
        out.append(f"use your memory ({memory.value} access)")
    out += _tools(old, new)
    out += _requires(old, new)
    out += _ask_only(old, new)
    out += _off_only(old, new)
    if old.tier and new.tier and _TIER[new.tier] > _TIER[old.tier]:
        out.append(f"run at the {new.tier.value} tier, where it was {old.tier.value}")
    return tuple(out)


def _folder(folder: Folder, new: WorkloadSpec) -> Folder | None:
    """The owner's folder for a still-declared path, tightened to the new ceiling; `None` if dropped or turned slot."""
    declared = slots.governing(new.capabilities.files if new.capabilities else (), folder.path)
    if declared is None:
        return None
    return folder._replace(mode=FsMode.RO) if folder.mode is FsMode.RW and declared.mode is FsMode.RO else folder


def _first_of_slot(folders: Sequence[Folder], kept: Sequence[Folder], new: WorkloadSpec) -> list[Folder]:
    """A path's folder carried as the first folder of its new slot, at `<path>/<name>`, mode tightened."""
    entry = slots.slot(new.capabilities.files if new.capabilities else ())
    if entry is None:
        return []
    taken = {name for folder in kept if (name := slots.folder_name(entry.path, folder.path)) is not None}
    out = []
    for folder in (f for f in folders if f.path == entry.path):
        name = slots.name_for(folder.host_dir, taken)
        taken.add(name)
        out.append(folder._replace(path=f"{entry.path}/{name}", mode=FsMode.RO if folder.mode is FsMode.RW and entry.mode is FsMode.RO else folder.mode))
    return out


def carried(old: WorkloadSpec, settings: Settings, new: WorkloadSpec, shown: Sequence[Effect]) -> Settings:
    """The settings after the update: new or redirected tools start as `shown`, others keep the owner's position, Off included."""
    before, positions = dict(old.directions or ()), dict(settings.tools)
    tools = tuple(sorted((e.name, positions[e.name] if e.name in positions and e.direction is before[e.name] and not e.off_only
                          and not (e.ask_only and positions[e.name] is Posture.ALLOW) else e.default) for e in shown))
    kept = [folder for row in settings.files if (folder := _folder(row, new)) is not None]
    files = tuple(sorted([*kept, *_first_of_slot(settings.files, kept, new)], key=lambda folder: folder.path))
    return dataclasses.replace(settings, tools=tools, files=files)
