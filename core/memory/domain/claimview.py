"""A claim as the owner's page lists it, and the rules of listing. Pure.

Pages are cut by a keyset on `(day, path, line)`, newest first, so a write between pages moves nothing passed.
"""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass

from core.memory.domain import claimid, lineage

__all__ = ["VIEWS", "DEFAULT_LIMIT", "MAX_LIMIT", "Key", "BadViewError", "BadCursorError", "View",
           "Scope", "ClaimView", "ClaimPage", "RosterEntry", "Totals", "parse_view", "encode_cursor",
           "decode_cursor"]

#: The views that take no argument (`area:<slug>`, `person:<name>` take one). `recent` is every live
#: claim; `people`, `areas`, `days` are the page's other tiers.
VIEWS = ("pinned", "head", "recent", "held", "people", "areas", "days")
DEFAULT_LIMIT = 50
MAX_LIMIT = 100

#: What a page is ordered and cut by: the claim's day ("" with no dated tag), its path, its line.
Key = tuple[str, str, int]


class BadViewError(ValueError):
    """A `view` that names none of the views."""

    field = "view"


class BadCursorError(ValueError):
    """A cursor this listing did not issue."""

    field = "cursor"


@dataclass(frozen=True)
class View:
    name: str
    arg: str = ""


@dataclass(frozen=True)
class Scope:
    """A cut by a space's areas: claims in their notes (`inside`), or every other claim."""

    areas: tuple[str, ...]
    inside: bool = True


@dataclass(frozen=True)
class Totals:
    """Counts by label of the live claims; `unlabeled` predate labels; `held` wait in `PENDING-HEAD.md`."""

    claims: int
    own: int
    outside: int
    tainted: int
    imported: int
    unlabeled: int


@dataclass(frozen=True)
class ClaimView:
    """One claim line: `state` `live`, `superseded` or `held`; `sha256` is its note's indexed digest ("" when held)."""

    id: str
    text: str
    source: str
    path: str
    line: int
    day: str | None = None
    kind: str = claimid.OTHER_KIND
    area: str | None = None
    pinned: bool = False
    state: str = "live"
    sha256: str = ""
    #: The claim this was built on, how many are built on it, and its live pin ("" for none).
    parent: str = ""
    derived: int = 0
    pin: str = ""

    @property
    def label(self) -> str:
        """`own`, `outside`, `tainted-derived` or `imported`; "" on a line that carries none."""
        return lineage.of(self.source)

    @property
    def person(self) -> str | None:
        return claimid.person_of(self.path) or None

    @property
    def tainted(self) -> bool:
        """Whether it came from outside content; an unlabeled line is unmeasured, not tainted."""
        return self.label in (lineage.OUTSIDE, lineage.DERIVED)

    @property
    def key(self) -> Key:
        return (self.day or "", self.path, self.line)


@dataclass(frozen=True)
class ClaimPage:
    claims: list[ClaimView]
    #: The cursor of the next page, or None on the last.
    next: str | None


@dataclass(frozen=True)
class RosterEntry:
    """An area or person: slug, live claims, last confirmed; `banner` for a `fast` area."""

    name: str
    count: int
    as_of: str | None
    banner: str = ""


def parse_view(raw: str) -> View:
    """`pinned`, `head`, `recent`, `held`, `area:<slug>` or `person:<name>`, else `BadViewError`."""
    name, colon, arg = (raw or "").strip().partition(":")
    arg = arg.strip()
    if name in VIEWS and not colon:
        return View(name)
    if name in ("area", "person") and arg:
        return View(name, arg.casefold() if name == "area" else arg)
    raise BadViewError(f"view must be one of {', '.join(VIEWS)}, area:<slug> or person:<name>; "
                       f"got {raw!r}")


def encode_cursor(last: ClaimView) -> str:
    """An opaque token for the page that follows `last`."""
    raw = json.dumps(last.key).encode()
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def decode_cursor(token: str) -> Key:
    """The key a token names; `BadCursorError` for one this listing did not issue, the empty string included."""
    try:
        day, path, line = json.loads(base64.urlsafe_b64decode(token + "=" * (-len(token) % 4)))
        if isinstance(day, str) and isinstance(path, str) and type(line) is int:
            return day, path, line
    except (ValueError, TypeError):
        pass
    raise BadCursorError("cursor is not a token this listing issued")
