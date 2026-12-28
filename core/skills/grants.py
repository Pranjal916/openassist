"""The owner's grant of a skill the owner accepted: an exact pin, `<name>@sha256:<hex>`, in the overlay's `skills`, and
the record of that accept in `skill-grants.json`.

The shipped policy grants no added skill; only the owner's accept of the bytes the card showed does. Both files
are on the console-only `policy` volume, so nothing the agent writes adds or keeps a pin. `accept` records and pins;
`switch` turns on only an accepted, loading, unflagged pin; `withdraw`, `withdraw_owner` and `withdraw_unnamed`
take back by this record, never by a registry row. The gateway accepts only exact pins. Every write holds
`rails.overlay_lock`, is atomic, preserves other keys, and asks the gateway to reload.
"""

from __future__ import annotations

import json
import logging
from collections.abc import Callable
from pathlib import Path

from core.security import gateway_client
from core.security import rails
from core.util.atomic import atomic_write_bytes

__all__ = ["pin", "accept", "switch", "withdraw", "withdraw_owner", "withdraw_unnamed", "flag", "record", "backfill", "NotAccepted", "HeldBack", "AUTHORED"]

log = logging.getLogger(__name__)

#: The owner of a learned skill's record; a plugin's is `plugin:<name>`.
AUTHORED = "authored"


class NotAccepted(LookupError):
    """No accept of the owner's recorded this pin, so their switch cannot grant it: a row the console did not register through a card."""


class HeldBack(ValueError):
    """The pin was accepted and may not be switched on: the sentence says why."""


def pin(name: str, bundle_sha256: str) -> str:
    return f"{name}@sha256:{bundle_sha256}"


def _store() -> Path:
    return rails.overlay_path().with_name("skill-grants.json")


def _load(path: Path) -> dict:
    """A JSON object file, or `{}` when there is none. `OSError` for one that is not an object: a write over it would lose what it holds."""
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        return {}
    if not raw.strip():
        return {}
    try:
        doc = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise OSError(f"{path} is not valid JSON ({exc}), so no skill grant was written") from None
    if not isinstance(doc, dict):
        raise OSError(f"{path} is not a JSON object, so no skill grant was written")
    return doc


def _records() -> dict[str, dict]:
    accepted = _load(_store()).get("accepted", {})
    return {k: v for k, v in accepted.items() if rails.is_overlay_skill_pin(k) and isinstance(v, dict)} if isinstance(accepted, dict) else {}


def _save_records(records: dict[str, dict]) -> None:
    atomic_write_bytes(_store(), (json.dumps({"accepted": records}, indent=2, sort_keys=True) + "\n").encode())


def _set_pins(change: Callable[[set[str]], set[str]]) -> None:
    """Apply `change` to the overlay's pins and write it if they moved."""
    path = rails.overlay_path()
    doc = _load(path)
    current = doc.get("skills", [])
    before = {p for p in current if rails.is_overlay_skill_pin(p)} if isinstance(current, list) else set()
    after = sorted(change(set(before)))
    if after == sorted(before) and isinstance(current, list) and len(before) == len(current):
        return
    if after:
        doc["skills"] = after
    else:
        doc.pop("skills", None)
    if doc:
        atomic_write_bytes(path, (json.dumps(doc, indent=2, sort_keys=True) + "\n").encode())
    else:
        path.unlink(missing_ok=True)
    rails.forget()
    said = _reload()
    if said:
        log.warning("skill grants: the gateway was not reloaded (%s); it reads them at its next start", said)


def _reload() -> str:
    try:
        return gateway_client.reload()
    except Exception as exc:                                              # noqa: BLE001 - never raises into the owner's write
        return f"{type(exc).__name__}: {exc}"


def _checked(name: str, bundle_sha256: str) -> str:
    wanted = pin(name, bundle_sha256)
    if not rails.is_overlay_skill_pin(wanted):
        raise ValueError(f"{wanted!r} is not <name>@sha256:<hex>")
    return wanted


def accept(name: str, bundle_sha256: str, *, owner: str, loads: bool) -> None:
    """Record the owner's accept of exactly these bytes and pin them if the card said they load; `ValueError`, `OSError`."""
    wanted = _checked(name, bundle_sha256)
    with rails.overlay_lock():
        records = _records()
        records[wanted] = {"owner": owner, "loads": bool(loads), "flagged": False}
        _save_records(records)
        if loads:
            _set_pins(lambda pins: pins | {wanted})


def switch(name: str, bundle_sha256: str, on: bool) -> None:
    """The owner's switch: off always unpins; on only for an accepted, loading, unflagged pin (`NotAccepted`, `HeldBack`)."""
    wanted = pin(name, bundle_sha256)
    with rails.overlay_lock():
        if not on:
            _set_pins(lambda pins: pins - {wanted})
            return
        found = _records().get(wanted)
        if found is None:
            raise NotAccepted(f"{name} was never added from a card you saw, so it cannot be switched on. Add it again from its card.")
        if not found.get("loads"):
            raise HeldBack(f"{name} carries scripts, which are listed and never loaded, so it stays off.")
        if found.get("flagged"):
            raise HeldBack(f"The daily safety check flagged {name}, so it stays off. Remove it, or add a fixed version.")
        _set_pins(lambda pins: pins | {wanted})


def withdraw(name: str, bundle_sha256: str) -> None:
    """Take back the pin, then the record: a cut pass must leave a record with no pin, never a pin `backfill` would re-record."""
    gone = pin(name, bundle_sha256)
    with rails.overlay_lock():
        _set_pins(lambda pins: pins - {gone})
        records = _records()
        if records.pop(gone, None) is not None:
            _save_records(records)


def withdraw_owner(owner: str) -> tuple[tuple[str, ...], tuple[str, ...]]:
    """Take back every record and pin `owner` holds; `(taken, carded)`. A `backfill` record's pin is taken but not `carded`,
    so no folder is deleted for it."""
    with rails.overlay_lock():
        records = _records()
        gone = {p for p, r in records.items() if r.get("owner") == owner}
        _set_pins(lambda pins: pins - gone)                     # the pins first, as `withdraw` says why
        if gone:
            _save_records({p: r for p, r in records.items() if p not in gone})
    return tuple(sorted(gone)), tuple(sorted(p for p in gone if not records[p].get("backfilled")))


def withdraw_unnamed(named: set[str]) -> tuple[str, ...]:
    """Take back every record-less pin no registry row names: an agent-written row under its name would otherwise be granted."""
    with rails.overlay_lock():
        records = _records()
        gone = {p for p in rails.accepted_skills() if p not in records and p not in named}
        if gone:
            _set_pins(lambda pins: pins - gone)
    for taken in sorted(gone):
        log.warning("skill grants: %s had no record of your accept and no registry row, so its grant was taken back; add it again from its card",
                    taken)
    return tuple(sorted(gone))


def flag(name: str, bundle_sha256: str) -> bool:
    """The daily safety check flagged these bytes: the pin goes, and the switch will not grant it again. True when a pin or record changed."""
    flagged = pin(name, bundle_sha256)
    with rails.overlay_lock():
        records = _records()
        changed = flagged in rails.accepted_skills()
        if flagged in records and not records[flagged].get("flagged"):
            records[flagged] = {**records[flagged], "flagged": True}
            _save_records(records)
            changed = True
        _set_pins(lambda pins: pins - {flagged})
    return changed


def backfill(owners: dict[str, tuple[str, bool]]) -> tuple[str, ...]:
    """Give each record-less overlay pin its implied record; returns the pins recorded.

    Only the owner's accept wrote pins before the store, so a pin is their accept. `owners` (the registry's word)
    can only narrow: an unnamed pin gets nothing, no pin is added or removed, no record rewritten. Records say
    `backfilled`. Idempotent."""
    with rails.overlay_lock():
        records = _records()
        pins = rails.accepted_skills()
        wrote = {p: {"owner": owners[p][0], "loads": True, "flagged": bool(owners[p][1]), "backfilled": True}
                 for p in sorted(pins) if p not in records and p in owners}
        if wrote:
            _save_records({**records, **wrote})
    return tuple(wrote)


def record(name: str, bundle_sha256: str) -> dict | None:
    """What the owner accepted for these bytes (`owner`, `loads`, `flagged`), or None when no card of theirs did. Never raises."""
    try:
        return _records().get(pin(name, bundle_sha256))
    except OSError:
        return None
