"""The overrides of Settings › Advanced on an installed plugin (`docs/specs/plugins.md`): the tier it is held to and the runtime its room asks for.

One of the owner's writes, on `postures`' write: one rename of the plugin's `settings.json`, its lines kept in the plugin's activity first, made again
on what a racing write left a few times and then refused.
"""

from __future__ import annotations

import dataclasses
from typing import TYPE_CHECKING, Any

from core.plugins.app.postures import _ADVANCED, TRIES, _conflict, _landed, _pick, _read, _record, _unsaved
from core.plugins.domain import risk
from core.plugins.domain.workload_spec import Runtime, Tier

if TYPE_CHECKING:
    from collections.abc import Mapping

    from core.plugins.adapters.policystore import PolicyStore
    from core.plugins.domain.settings import Settings
    from core.plugins.ports import Changes

__all__ = ["set_overrides"]


def _tier_line(computed: Tier, before: Tier, after: Tier, override: Tier | None) -> str:
    if override is None:
        said = f"You removed the tier override {_ADVANCED}: it is the computed tier again, {computed.value} (it was {before.value})."
    else:
        verb = "lowered" if list(Tier).index(after) < list(Tier).index(before) else "raised"
        said = f"You {verb} the tier from {before.value} to {after.value} {_ADVANCED}; the computed tier is {computed.value}."
    if before is Tier.HIGH:
        return f"{said} Its folders can now be given read-write on its page."
    return f"{said} Its folders are now read-only." if after is Tier.HIGH else said


def _runtime_line(computed: Tier, was: Runtime, now: Runtime, *, picked: bool) -> str:
    said = (f"You set the runtime to {now.value} {_ADVANCED}." if picked
            else f"You removed the runtime setting {_ADVANCED}: its room asks for {now.value} again, the runtime it was accepted under.")
    if computed is Tier.HIGH and list(Runtime).index(now) < list(Runtime).index(was):
        said += f" That weakens its isolation: it was on {was.value}."
    return f"{said} Its room starts only if the engine lists {now.value}."


def set_overrides(store: PolicyStore, changes: Changes, name: str, given: Mapping[str, Any]) -> Settings:
    """Save the overrides `given` (`tier_override`, `runtime`; `None` removes one) in one rename and answer the settings now in force. One that
    equals what the plugin was accepted with is stored as none, and a save that changes nothing writes and says nothing. Each try works out
    its lines from the settings it read and keeps them before its rename; a try that loses a race says its change was not saved, and the
    next one starts from what the race left. A tier moves no posture, but raising it to high writes every folder read-only in the same
    rename. `Refusal` for a name that is not a tier or a runtime."""
    tier = _pick(Tier, given["tier_override"], "bad_tier") if "tier_override" in given else None
    runtime = _pick(Runtime, given["runtime"], "bad_runtime") if "runtime" in given else None
    for _ in range(TRIES):
        plugin = _read(store, name)
        spec, before = plugin.spec, plugin.settings
        assert spec.tier is not None
        installed = spec.runtime or Runtime.RUNC
        after = before
        if "tier_override" in given:
            after = dataclasses.replace(after, tier_override=None if tier is spec.tier else tier)
        if "runtime" in given:
            after = dataclasses.replace(after, runtime=None if runtime is installed else runtime)
        if after == before:
            return before
        now, was = after.tier_in_force(spec.tier), before.tier_in_force(spec.tier)
        if now is not was and (mode := risk.files_mode(now)) is not None:
            after = dataclasses.replace(after, files=tuple(folder._replace(mode=mode) for folder in after.files))
        lines = [_tier_line(spec.tier, was, now, after.tier_override)] if after.tier_override is not before.tier_override else []
        lines += ([_runtime_line(spec.tier, before.runtime or installed, after.runtime or installed, picked=after.runtime is not None)]
                  if after.runtime is not before.runtime else [])
        _record(changes, name, lines)
        if _landed(store, changes, name, plugin, after, lines):
            return after
        _unsaved(changes, name, lines)
    raise _conflict()
