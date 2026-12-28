"""What a lever IS, before anything declares one.

The vocabulary the CLI, API, UI contract and registry share, apart from the catalogue of declared settings.
Re-exported from `store.py`, so `from core.settings.store import Setting` keeps working.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any, Literal, NamedTuple

__all__ = ["Setting", "Override", "UnknownSetting", "BadValue", "ReadOnly",
           "GLOBAL", "CONVERSATION", "SCOPES", "SOURCES", "BINDINGS"]

GLOBAL = "global"
CONVERSATION = "conversation"
SCOPES = (GLOBAL, CONVERSATION)

#: Who moved a lever. `offer` is the one-tap raise when a turn dies at its cap (clearing an obstacle, not
#: choosing a policy); `agent` is the assistant changing it while answering, a different fact from the owner
#: typing it.
SOURCES = ("owner", "offer", "cli", "job", "agent")


class Override(NamedTuple):
    """One stored override, with who wrote it and when.

    Both are optional: a file-backed lever has no row, and an old row may lack them. `None` is drawn as
    silence, never a timestamp invented from a file's mtime.
    """

    value: Any
    #: One of `SOURCES`, or `None` when the stored string is not one this build knows.
    set_by: str | None
    updated_ms: int | None


class UnknownSetting(KeyError):
    """A key the registry does not declare. Refused rather than stored — an accepted
    unknown key is a setting that appears to work and controls nothing."""


class BadValue(ValueError):
    """A declared key with a value outside its type or bounds."""


class ReadOnly(BadValue):
    """A write to a lever no writer may move; the message is the reason, in a sentence an owner can read."""


#: Where a lever's value is stored, so a file-backed lever needs no second screen:
#:
#: * `store`    — the `settings` table; the only store with a scope column, so per-conversation overrides live
#:   here.
#: * `routing`  — `./data/routing.json` over `config/routing.json` (`core/config/routing.py`).
#: * `schedule` — `./data/schedule-overrides.json` over `config/schedule.json`.
#: * `policy`   — the gateway's `policy-overlay.json`, its `ask` block only; a write is followed by a gateway
#:   reload.
BINDINGS = ("store", "routing", "schedule", "policy")


@dataclass(frozen=True)
class Setting:
    """One lever, described completely enough that a UI can render it unaided."""

    key: str
    label: str
    help: str
    default: Any
    kind: Literal["int", "float", "bool", "enum", "string", "list"] = "int"
    minimum: float | None = None
    maximum: float | None = None
    unit: str = ""
    group: str = "general"
    #: Which scopes may hold an override.
    scopes: tuple[str, ...] = (GLOBAL,)
    #: Which store holds this lever's value. See `BINDINGS`.
    binding: str = "store"
    #: For `binding != "store"`: the key in that file and its object; `models.chain` is (`nest="models"`,
    #: `field="chain"`).
    nest: str | None = None
    field: str = ""
    #: Why this lever cannot act right now, or None. Called at describe time (it usually depends on another
    #: lever); the screen renders it disabled with the sentence, never silently.
    inert: Any = None
    #: `enum`: the permitted values in picker order; `list`: the values each element may take. With no choices
    #: `coerce` refuses everything but the setting's own default, so a machine with no local models still
    #: saves the default.
    choices: tuple[str, ...] = ()
    #: Order within the group; ties break on the key. For dials that are a ladder, where alphabetical reads
    #: wrong.
    order: int = 0
    #: The manual page (`docs/manual/<slug>.md`) that explains this lever. A pointer only (no screen serves
    #: it); set only where a human checked the page explains it, since a wrong slug is worse than none.
    manual_slug: str | None = None
    #: On the first screen of Settings, above every other reading. A cross-cut of groups, so a lever appears
    #: here and in its group; declared on the lever so retiring one needs no screen edit.
    featured: bool = False
    #: Why no writer may move this lever, or None. Enforced in `store._prepare`, so every write path inherits
    #: it. Clearing back to the default is not a write and stays open.
    read_only: str | None = None
    #: `string`: an empty value is a real answer. `ntfy.topic`: empty switches push off, and the store drops
    #: the key.
    allow_empty: bool = False
    #: `enum`: old stored words and the value each reads as, read only (`store._rows`); a write of one is
    #: refused. `chat.mode`'s `ask` and `act` read as Manual, never as absent, which would leave a looser
    #: global in force.
    retired: tuple[tuple[str, str], ...] = ()

    def coerce(self, value: Any) -> Any:
        """The value as this setting's type, or `BadValue`. Strict about bools: `True` is not a token cap of
        1."""
        if self.kind == "string":
            if not isinstance(value, str):
                raise BadValue(f"{self.key} expects text, got {value!r}")
            text = value.strip()
            if not text:
                if self.allow_empty:
                    return ""
                raise BadValue(f"{self.key} cannot be empty")
            if "\n" in text or "\r" in text:
                raise BadValue(f"{self.key} is one line, not several")
            if len(text) > 40:
                raise BadValue(f"{self.key} is at most 40 characters, got {len(text)}")
            return text
        if self.kind == "list":
            # An ordered list (`models.chain`): kept as given; a repeat is refused, not dropped.
            if not self.choices:
                # Nothing to offer (no local models): the lever's own default still saves; anything else is
                # refused.
                if (isinstance(value, (list, tuple))
                        and list(value) == list(self.default or [])):
                    return list(value)
                raise BadValue(f"{self.key} is a list with no choices declared")
            if not isinstance(value, (list, tuple)):
                raise BadValue(f"{self.key} expects a list, got {value!r}")
            items = [item.strip() if isinstance(item, str) else item for item in value]
            for item in items:
                if not isinstance(item, str) or item not in self.choices:
                    raise BadValue(f"{self.key}: {item!r} is not a model this install can "
                                   f"offer")
            if len(set(items)) != len(items):
                raise BadValue(f"{self.key} names a model twice")
            if self.maximum is not None and len(items) > self.maximum:
                raise BadValue(f"{self.key} holds at most {self.maximum:g} entries")
            return items
        if self.kind == "enum":
            if not self.choices:
                # Nothing to offer (no local models): the default still saves so the row is not un-saveable;
                # anything else is refused, which still catches misdeclared levers.
                text = value if isinstance(value, str) else str(value)
                if text == self.default:
                    return text
                raise BadValue(f"{self.key} is an enum with no choices declared")
            text = value if isinstance(value, str) else str(value)
            if text not in self.choices:
                raise BadValue(
                    f"{self.key} must be one of {', '.join(self.choices)}, got {value!r}")
            return text
        if self.kind == "bool":
            if not isinstance(value, bool):
                raise BadValue(f"{self.key} expects true or false, got {value!r}")
            return value
        if isinstance(value, bool):
            raise BadValue(f"{self.key} expects a number, got {value!r}")
        # int(8.9) is 8: refuse the fraction rather than bounds-check its floor.
        if self.kind == "int" and isinstance(value, float) and not value.is_integer():
            raise BadValue(f"{self.key} expects a whole number, got {value!r}")
        try:
            out = int(value) if self.kind == "int" else float(value)
        except (TypeError, ValueError, OverflowError):
            # OverflowError: float(10**400). An int has no such limit and falls to the bounds.
            raise BadValue(f"{self.key} expects {self.kind}, got {value!r}") from None
        if self.kind == "float" and not math.isfinite(out):
            raise BadValue(f"{self.key} expects a finite number, got {value!r}")
        if self.minimum is not None and out < self.minimum:
            raise BadValue(f"{self.key} must be at least {self.minimum:g}{self.unit}")
        if self.maximum is not None and out > self.maximum:
            raise BadValue(f"{self.key} must be at most {self.maximum:g}{self.unit}")
        return out

    def to_dict(self) -> dict:
        return {
            "key": self.key, "label": self.label, "help": self.help,
            "default": self.default, "kind": self.kind, "unit": self.unit,
            "minimum": self.minimum, "maximum": self.maximum,
            "group": self.group, "scopes": list(self.scopes),
            "binding": self.binding, "choices": list(self.choices),
            "manual_slug": self.manual_slug, "featured": self.featured,
        }

