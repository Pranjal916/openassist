"""The risk profile: a plugin's tier, computed from what it declares.

`config/risk-profile.json` holds ordered rows; the first match wins and the card names it. The floor is not a
row: a plugin with inferred fields is `high` whatever the rows say. A tier changes starting positions, folder
modes and card strictness, never the runtime. Inputs are facts read from the plugin, never its own labels,
except the upstream maintenance the owner's list records.
"""

from __future__ import annotations

import dataclasses
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from types import MappingProxyType
from typing import Any

from core.plugins.domain import effects
from core.plugins.domain.block import CheckedEntry, Server, ToolRule
from core.plugins.domain.fields import choice, exact, text
from core.plugins.domain.image import ImageKind
from core.plugins.domain.upstream import Upstream, maintained
from core.plugins.domain.workload_spec import Direction, FsMode, MemoryAccess, Tier

__all__ = ["FLOOR", "INPUTS", "Assessment", "HostClass", "Inputs", "Profile", "Publisher", "Row", "assess", "assess_entry", "files_mode",
           "host_class", "inputs_of", "of_entry"]

#: No row lowers a plugin below this when a field of it was inferred. The override of Settings › Advanced is the owner's, and it is logged.
FLOOR = Tier.HIGH
#: More hosts than this is a plugin that can reach "any" of them: the room's ACL is exact names, and nine is not a list anyone read.
NAMED_HOSTS_MAX = 8
#: The longest age the profile may call maintained: ten years is no rule.
MAX_AGE_DAYS = 3650


class Publisher(StrEnum):
    OURS = "ours"
    CHECKED = "checked"
    OTHER = "other"


class HostClass(StrEnum):
    NONE = "none"
    NAMED = "named"
    OPEN = "open"


@dataclass(frozen=True)
class Inputs:
    publisher: Publisher
    #: The plugin brought its own block, so what its room is given is declared and not inferred.
    block: bool
    hosts: HostClass
    memory: MemoryAccess = MemoryAccess.NONE
    #: It is given a folder.
    files: bool = False
    #: Distinct scopes across its services and oauth secrets.
    scopes: int = 0
    #: Tools the server labels destructive, and tools that send, which only the checked list's rows or a block can say.
    destructive_tools: int = 0
    send_tools: int = 0
    maintained: bool = False
    #: An image of Docker's own `mcp/` namespace, which only Docker publishes to.
    signed: bool = False
    #: The fields inference filled in. Not an input of a row: the floor reads it.
    inferred: tuple[str, ...] = ()
    #: Nobody reviewed the source's code (a pasted package); read by the floor, so no profile can lower it.
    unreviewed: bool = False
    #: Its room can reach a host over SSH, where a command it is given runs as whatever that host's login allows.
    shell: bool = False


INPUTS = tuple(f.name for f in dataclasses.fields(Inputs) if f.name not in ("inferred", "unreviewed"))
_WORDS: Mapping[str, type[StrEnum]] = MappingProxyType({"publisher": Publisher, "hosts": HostClass, "memory": MemoryAccess})
_FLAGS = ("block", "files", "maintained", "shell", "signed")


def _count(value: object, where: str) -> int:
    if isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 10_000:
        return value
    raise ValueError(f"{where}: not a count")


@dataclass(frozen=True)
class Cond:
    """One input's condition: any of some words, a flag, or a count within `low` and `high`."""

    any_of: frozenset[Any] | None = None
    low: int = 0
    high: int = 10_000

    def holds(self, value: object) -> bool:
        if self.any_of is not None:
            return value in self.any_of
        return isinstance(value, int) and self.low <= value <= self.high

    @classmethod
    def from_json(cls, key: str, raw: object) -> Cond:
        where = f"rows.when.{key}"
        if key in _WORDS:
            values = raw if isinstance(raw, list) else [raw]
            if not values:
                raise ValueError(f"{where}: no word")
            return cls(frozenset(choice(_WORDS[key], value, where) for value in values))
        if key in _FLAGS:
            if not isinstance(raw, bool):
                raise ValueError(f"{where}: true or false")
            return cls(frozenset({raw}))
        if isinstance(raw, int) and not isinstance(raw, bool):
            return cls(low=_count(raw, where), high=raw)
        if not isinstance(raw, dict):
            raise ValueError(f"{where}: a count, or a range with a min or a max")
        body = exact(raw, (), where, optional=("min", "max"))
        if not body:
            raise ValueError(f"{where}: a range needs a min or a max")
        low, high = _count(body.get("min", 0), where), _count(body.get("max", 10_000), where)
        if low > high:
            raise ValueError(f"{where}: min is above max")
        return cls(low=low, high=high)


@dataclass(frozen=True)
class Row:
    name: str
    #: (input, condition), all of which must hold; none holds for everything.
    when: tuple[tuple[str, Cond], ...]
    tier: Tier
    #: The tier's reason in plain words, for the card and for the warning on a destructive or send flip.
    reason: str

    def matches(self, inputs: Inputs) -> bool:
        return all(cond.holds(getattr(inputs, key)) for key, cond in self.when)

    @classmethod
    def from_dict(cls, raw: object) -> Row:
        body = exact(raw, ("name", "when", "tier", "reason"), "rows")
        when = body["when"]
        if not isinstance(when, dict):
            raise ValueError("rows.when: not an object")
        if unknown := sorted(str(key) for key in when if key not in INPUTS):
            raise ValueError(f"rows.when: {', '.join(unknown)} is not an input of the profile")
        return cls(text(body["name"], r"[a-z][a-z0-9-]{0,39}", "rows.name"),
                   tuple(sorted(((key, Cond.from_json(key, value)) for key, value in when.items()), key=lambda pair: pair[0])),
                   choice(Tier, body["tier"], "rows.tier"), text(body["reason"], r"[^\x00-\x1f]{1,200}", "rows.reason"))


@dataclass(frozen=True)
class Profile:
    rows: tuple[Row, ...]
    #: A release this many days old, or newer, is maintained.
    maintained_within_days: int

    @classmethod
    def from_dict(cls, raw: object) -> Profile:
        body = exact(raw, ("version", "maintained_within_days", "rows"), "profile")
        days, rows = body["maintained_within_days"], body["rows"]
        if type(body["version"]) is not int or body["version"] != 1 or not isinstance(rows, list) or not rows:
            raise ValueError("profile: version 1 and a list of rows")
        if type(days) is not int or not 0 < days <= MAX_AGE_DAYS:
            raise ValueError(f"profile.maintained_within_days: a number of days up to {MAX_AGE_DAYS}")
        parsed = tuple(Row.from_dict(row) for row in rows)
        if len({row.name for row in parsed}) != len(parsed):
            raise ValueError("profile: a row is named twice")
        if [bool(row.when) for row in parsed] != [True] * (len(parsed) - 1) + [False]:
            raise ValueError("profile: the last row, and only the last, matches everything")
        return cls(parsed, days)


@dataclass(frozen=True)
class Assessment:
    tier: Tier
    #: The row that matched, which the floor does not change.
    rule: str
    reason: str
    #: Code raised the tier to the floor: the row said less.
    floored: bool
    inferred: tuple[str, ...] = ()


def assess(inputs: Inputs, profile: Profile) -> Assessment:
    """The first row of the profile that matches, then the floor. A profile that matches nothing is `high`."""
    row = next((candidate for candidate in profile.rows if candidate.matches(inputs)), None)
    tier, rule, reason = (row.tier, row.name, row.reason) if row else (Tier.HIGH, "none", "no row of the profile applies")
    said = "; ".join([*([f"{', '.join(inputs.inferred)} inferred, not declared"] if inputs.inferred else []),
                      *(["nothing in it was reviewed"] if inputs.unreviewed else [])])
    if not said:
        return Assessment(tier, rule, reason, False)
    if list(Tier).index(tier) >= list(Tier).index(FLOOR):
        return Assessment(tier, rule, f"{said}; {reason}", False, inputs.inferred)
    return Assessment(FLOOR, rule, said, True, inputs.inferred)


def host_class(hosts: Sequence[str], *, patterns: bool = False) -> HostClass:
    """`patterns`: the source allowed a suffix, which no room can be given exactly, so the plugin is open however few names it also lists."""
    if patterns or len(hosts) > NAMED_HOSTS_MAX:
        return HostClass.OPEN
    return HostClass.NAMED if hosts else HostClass.NONE


def inputs_of(server: Server, tools: Sequence[Mapping[str, Any]], *, publisher: Publisher, upstream: Upstream | None,
              today: date, within_days: int, inferred: tuple[str, ...] = (), patterns: bool = False, unreviewed: bool = False) -> Inputs:
    """The inputs for one server; ours is exempt from "unrecorded counts as unmaintained" (no upstream)."""
    rules = {rule.name: rule for rule in server.tools}
    send = destructive = 0
    for tool in tools:
        name = str(tool["name"])
        send += effects.direction(tool, rules.get(name, ToolRule(name)))[0] is Direction.SEND
        destructive += effects.label(tool) == "destructive"
    scopes = {s for service in server.services for s in service.scopes} | {s for secret in server.secrets for s in secret.scopes}
    return Inputs(publisher, not inferred, host_class(server.hosts, patterns=patterns), server.capabilities.memory,
                  bool(server.capabilities.files), len(scopes), destructive, send,
                  publisher is Publisher.OURS or maintained(upstream, today, within_days),
                  server.image.kind is ImageKind.OCI and server.image.ref.startswith("mcp/"), inferred, unreviewed,
                  any(row.scheme == "ssh" for row in server.lan))


def of_entry(entry: CheckedEntry, tools: Sequence[Mapping[str, Any]], today: date, within_days: int, *, publisher: Publisher = Publisher.CHECKED,
             inferred: tuple[str, ...] = (), unreviewed: bool = False) -> Inputs:
    """The inputs for a one-server plugin: checked entries declare everything; registry and unreviewed ones carry
    `inferred`, which floors them."""
    (server,) = entry.block.servers
    return inputs_of(server, tools, publisher=publisher, upstream=entry.upstream, today=today, within_days=within_days, inferred=inferred,
                     unreviewed=unreviewed)


def assess_entry(entry: CheckedEntry, tools: Sequence[Mapping[str, Any]], profile: Profile, today: date, *, publisher: Publisher = Publisher.CHECKED,
                 inferred: tuple[str, ...] = (), unreviewed: bool = False) -> Assessment:
    return assess(of_entry(entry, tools, today, profile.maintained_within_days, publisher=publisher, inferred=inferred, unreviewed=unreviewed), profile)


def files_mode(tier: Tier) -> FsMode | None:
    """A folder's mode: read-only on a high tier, else none (the declared widest); the store applies it on every write."""
    return FsMode.RO if tier is Tier.HIGH else None
