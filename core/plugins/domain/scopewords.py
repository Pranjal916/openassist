"""An OAuth scope list in the words a person says it (the install card's first Can line, `installcard.can`).

A card used to print the scope URLs themselves in its headline sentence ("use google as you, with https://www.googleapis.com/auth/gmail.readonly, ..."): three wrapped
lines of addresses before the owner reached the Hosts row that names the same thing. The words are a TABLE of the scopes the shipped consent manifests know, keyed by the exact
scope string, and nothing is guessed from a scope's spelling: a scope the table does not know is said as itself (a short one) or counted (a URL), so the sentence never
claims less than the scope grants. The exact scopes stay on the card, in its Hosts section, and in the card's plain text (`installcard.text`), which the tap signs.
"""

from __future__ import annotations

import functools
from collections.abc import Callable, Sequence
from typing import Any
from pathlib import Path

__all__ = ["plain", "sending", "use_line"]


def _known() -> dict[str, tuple[str, str]]:
    """scope -> (what it reaches, what it may do there), from each consent manifest's `scope_words` (`config/connectors/<name>.json`): a vendor's words live with its manifest, not in core."""
    from core.plugins.connectors import manifest

    return _read(manifest.manifest_dir(), manifest.load_all)


@functools.cache
def _read(directory: Path, load_all: Callable[[], Sequence[Any]]) -> dict[str, tuple[str, str]]:
    """Read once per directory: a card is drawn often and the manifests change only with a release. `directory` is the cache's key, so a test that points the manifests elsewhere reads those."""
    return {str(scope): (str(area), str(verb)) for m in load_all() for scope, area, verb in m.raw.get("scope_words") or ()}


_ORDER = ("read", "draft", "send", "read and change", "read and edit", "manage labels of")


def _joined(items: Sequence[str]) -> str:
    return items[0] if len(items) == 1 else f"{', '.join(items[:-1])} and {items[-1]}"


def plain(scopes: Sequence[str]) -> str | None:
    """"read, draft and send mail; read calendar" for the scopes a Gmail and Calendar plugin names, or None when this table knows none of them (the card then lists them as they are).
    Where a scope reads and another edits the same thing, the wider one is said alone. A scope the table does not know is added as itself when it is short, or counted when it is a URL."""
    known_by = _known()
    verbs: dict[str, list[str]] = {}
    other: list[str] = []
    for scope in scopes:
        known = known_by.get(scope)
        if known is None:
            other.append(scope)
            continue
        area, verb = known
        if verb not in verbs.setdefault(area, []):
            verbs[area].append(verb)
    if not verbs:
        return None
    parts = []
    for area, held in verbs.items():
        if "read and edit" in held:
            held = [v for v in held if v not in ("read", "draft")]
        elif "read and change" in held:
            held = [v for v in held if v != "read"]
        held.sort(key=lambda verb: _ORDER.index(verb) if verb in _ORDER else len(_ORDER))     # a verb a manifest names that this order lacks is said last
        parts.append(f"{_joined(held)} {area}")
    urls = [o for o in other if o.startswith(("http://", "https://"))]
    parts += [o for o in other if o not in urls]
    if urls:
        parts.append(f"{len(urls)} more permission{'s' if len(urls) != 1 else ''} it names")
    return "; ".join(parts)


def sending(scopes: Sequence[str]) -> list[str]:
    """The scopes among `scopes` that the shipped manifests' words say send something (verb `send`), in `scopes`' order: what a page offers to grant on its own."""
    known_by = _known()
    return [scope for scope in scopes if known_by.get(scope, ("", ""))[1] == "send"]


def use_line(service: str, scopes: Sequence[str], *, as_well: bool = False) -> str:
    """The Can line for a sign-in: "use google as you: read, draft and send mail; read calendar". A list the table does not know is the list itself (`with a, b`). `as_well` is for what an
    update adds over what was accepted."""
    said = plain(scopes)
    return f"use {service} as you: {said}" + (" as well" if as_well else "") if said else f"use {service} as you, with {', '.join(scopes)}" + (" as well" if as_well else "")
