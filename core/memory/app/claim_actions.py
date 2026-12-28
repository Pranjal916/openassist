"""The owner's verbs on claims: create, and edit, pin, unpin, forget and move one.

Each verb answers the claim as it stands afterwards with its trace (`Acted`). Every note is written once,
from one read against its digest, so a write in between is refused. `MoveClaim` writes the target first,
so a failure leaves the claim in both places and a rerun finishes. One `trace_id` per call, one revert.
An id hashes where a claim stands and what it says, so an unknown id means the claim changed.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Protocol

from core.memory.claimverbs import Acted, ClaimGone, NoRoom, NotPinned, Remains
from core.memory.domain import caps as caps_mod
from core.memory.domain import claimedit, claimid, memcap
from core.memory.domain.claimview import ClaimView
from core.memory.domain.shapes import MEMORY_FILE

__all__ = ["Acted", "ClaimGone", "NoRoom", "NotPinned", "Changed", "Located", "ClaimNotes",
           "CreateClaim", "EditClaim", "PinClaim", "UnpinClaim", "ForgetClaim", "MoveClaim",
           "STORES", "UNTOUCHED", "remains"]

_HEAD_FULL = ("MEMORY.md has no room for another pin: unpin or forget one first, "
              "or let `openassist memory curate` consolidate it")


class Changed(Exception):  # noqa: N818
    """The note is not the one the caller read: `expected` and `found` are the two digests."""

    def __init__(self, expected: str, found: str) -> None:
        super().__init__(f"the note has changed since it was read ({found[:12]}, not {expected[:12]})")
        self.expected = expected
        self.found = found


@dataclass(frozen=True)
class Located:
    """A live claim as its note holds it now: `note` text and `sha256` read together, `line_no` as `folder.claims`
    numbers, `live` every live `(line_no, text)`."""

    path: str
    line_no: int
    text: str
    source: str
    sha256: str
    note: str
    live: tuple[tuple[int, str], ...] = ()

    @property
    def pinned(self) -> bool:
        return self.line_no in claimid.pins_of(self.path, self.note)


class ClaimNotes(Protocol):
    def locate(self, claim_id: str) -> Located:
        """The live claim with this id, read from its note; `ClaimGone` when no note holds it."""

    def read(self, path: str) -> tuple[str, str]:
        """`(digest, text)` of a note; a missing note has `NEW_FILE` and the text a first write starts from."""

    def write(self, path: str, text: str, *, expect: str, trace_id: str) -> None:
        """Replace a note's text if its digest is still `expect`, else raise `Changed`; then index it."""

    def day_note(self) -> tuple[str, str]:
        """`(path, heading)` of today's note, which a fact the owner tells the page waits in."""

    def target(self, *, area: str, person: str) -> tuple[str, str]:
        """`(path, heading)` of the note a claim moves into; `ValueError` for a name that is none."""

    def refuse_secret(self, text: str) -> None:
        """Raise when `text` is shaped like a credential, which no note of the owner's should hold."""

    def view_at(self, path: str, line_no: int) -> ClaimView:
        """The claim now on that line; `IndexBehind` when the index does not match the written note."""

    def pin_of(self, origin_id: str) -> ClaimView | None:
        """The live pin that is a copy of the claim with this id."""

    def derived_of(self, claim_id: str) -> list[ClaimView]:
        """Every live claim built on this one, and on those: what a forget takes with it."""

    def today(self) -> str:
        """The owner's calendar day."""


class _Verb:
    def __init__(self, notes: ClaimNotes) -> None:
        self._notes = notes

    def _strike(self, at: Located, why: str, trace_id: str) -> ClaimView:
        """Strike the claim where it stands; a strike keeps the claim's id and makes it history."""
        out = claimedit.strike(at.note, at.line_no, self._notes.today(), why)
        self._notes.write(at.path, out, expect=at.sha256, trace_id=trace_id)
        return self._notes.view_at(at.path, at.line_no)

    def _worded(self, text: str, *names: str) -> str:
        """The claim's wording, refused past `claim_chars` or when secret-shaped (the head goes to the provider every turn)."""
        limit, wording = caps_mod.caps()["claim_chars"], claimedit.fact(text)
        if len(wording) > limit:
            raise ValueError(f"a claim is at most {limit} characters; this one has {len(wording)}")
        if max((len(name.strip()) for name in names), default=0) > limit:
            raise ValueError(f"a name is at most {limit} characters")
        self._notes.refuse_secret(wording)
        return wording

    @staticmethod
    def _room(path: str, before: str, after: str, why: str) -> None:
        """Refuse a write that leaves `MEMORY.md` past `memory_md_bytes` and larger than it was."""
        if path == MEMORY_FILE and memcap.grows_past_cap(before, after):
            raise NoRoom(why)


class CreateClaim(_Verb):
    def __call__(self, text: str, *, head: bool = False, day: bool = False, area: str = "",
                 person: str = "", trace_id: str) -> Acted:
        """Write a claim the owner typed: under the head's `## Pinned`, at the end of today's note, or of the
        area's or person's note (made when absent).

        The owner's surface, so the `held` policy does not apply. Over `claim_chars` is `ValueError`;
        secret-shaped is refused. A line already standing exactly so writes nothing."""
        self._worded(text, area, person)
        line = claimedit.claim_line(text, claimedit.owner_source(self._notes.today()))
        if head:
            path = MEMORY_FILE
            sha, note = self._notes.read(path)
            out, line_no = claimedit.pinned(note, line)
            self._room(path, note, out, _HEAD_FULL)
        else:
            path, heading = (self._notes.day_note() if day
                             else self._notes.target(area=area, person=person))
            sha, note = self._notes.read(path)
            out, line_no = claimedit.appended(note, line, heading)
        if out == note:
            return Acted(self._notes.view_at(path, line_no))
        self._notes.write(path, out, expect=sha, trace_id=trace_id)
        return Acted(self._notes.view_at(path, line_no), trace_id)


class EditClaim(_Verb):
    def __call__(self, claim_id: str, text: str, expect_sha256: str, *, trace_id: str) -> Acted:
        """Strike the line and write the new wording under it in one write; the source (label, day) is kept.

        Wording already standing live is not written twice; unchanged wording writes nothing."""
        at = self._notes.locate(claim_id)
        if at.sha256 != expect_sha256:
            raise Changed(expect_sha256, at.sha256)
        line, wording = claimedit.claim_line(text, at.source), claimedit.fact(text)
        if wording == claimid.normalise(at.text):
            return Acted(self._notes.view_at(at.path, at.line_no))
        self._worded(text)
        standing = next((n for n, held in at.live if n != at.line_no
                         and claimid.normalise(held).casefold() == wording.casefold()), None)
        then = [] if standing else [line]
        out = claimedit.strike(at.note, at.line_no, self._notes.today(), "edited by the owner", *then)
        self._room(at.path, at.note, out, "MEMORY.md has no room for the longer wording: shorten "
                   "it, or unpin or forget a claim first")
        self._notes.write(at.path, out, expect=at.sha256, trace_id=trace_id)
        return Acted(self._notes.view_at(at.path, standing or at.line_no + 1), trace_id)


class PinClaim(_Verb):
    def __call__(self, claim_id: str, *, trace_id: str) -> Acted:
        """Copy the claim under `## Pinned`, its source carrying `claim_id`; an existing pin is the answer."""
        at = self._notes.locate(claim_id)
        if at.pinned:
            return Acted(self._notes.view_at(at.path, at.line_no))
        if (held := self._notes.pin_of(claim_id)) is not None:
            return Acted(held)
        line = claimedit.claim_line(at.text, claimedit.pin_source(at.source, claim_id))
        sha, head = self._notes.read(MEMORY_FILE)
        out, line_no = claimedit.pinned(head, line)
        if out == head:
            # The same words already stand pinned (from another day, or another note): that pin is the answer, and nothing is written.
            return Acted(self._notes.view_at(MEMORY_FILE, line_no))
        self._room(MEMORY_FILE, head, out, _HEAD_FULL)
        self._notes.write(MEMORY_FILE, out, expect=sha, trace_id=trace_id)
        return Acted(self._notes.view_at(MEMORY_FILE, line_no), trace_id)


class UnpinClaim(_Verb):
    def __call__(self, claim_id: str, *, trace_id: str) -> Acted:
        """Strike a pin by its own id; the original is untouched. A live non-pin is `NotPinned`."""
        at = self._notes.locate(claim_id)
        if not at.pinned:
            raise NotPinned(claim_id)
        return Acted(self._strike(at, "unpinned by the owner", trace_id), trace_id)


class ForgetClaim(_Verb):
    def __call__(self, claim_id: str, *, trace_id: str) -> Acted:
        """Strike this line and every live claim built on it (`derived_of`), under one trace.

        A pin of it stays until unpinned; a pin of a derived claim goes with it."""
        at = self._notes.locate(claim_id)
        built = self._notes.derived_of(claim_id)
        struck = self._strike(at, "forgotten by the owner", trace_id)
        also = []
        for child in built:
            # Each is read afresh: an earlier strike of the same note moved its digest.
            try:
                found = self._notes.locate(child.id)
            except ClaimGone:
                continue            # struck by an earlier step of this very forget
            also.append(self._strike(found, f"forgotten with the claim it was built on "
                                            f"({at.text[:60]})", trace_id))
        return Acted(struck, trace_id, tuple(also))


#: Where words the owner forgot can still be, in the order a forget's sheet lists them. A forget changes none of them.
STORES = ("chats", "index", "traces", "snapshots", "undo log")
#: How long a count of `STORES` may take in all: a store not counted by then reads None ("could not check"), so a month-old trace table cannot hold a forget's answer.
BUDGET_S = 2.0
#: Named, never read: a backup is sealed, the audit chain is append-only, and what reached a model provider left this machine.
UNTOUCHED = ("backups", "the audit chain", "the model provider")


def remains(phrases: Sequence[str], count: Mapping[str, Callable[[tuple[str, ...], float], int]]) -> Remains:
    """How many of each of `STORES` hold one of `phrases` (whitespace folded, repeats dropped without case), by `count[store]`.

    The owner chooses the phrases and each store matches them literally. Each counter is handed the `time.monotonic()` deadline `BUDGET_S`
    from now and raises `TimeoutError` or `sqlite3.Error` past it; a store that cannot be read, or is not counted in time, counts None."""
    deadline = time.monotonic() + BUDGET_S
    first: dict[str, str] = {}
    for phrase in phrases:
        first.setdefault(" ".join(phrase.split()).casefold(), " ".join(phrase.split()))
    said, held = tuple(first.values()), []
    for store in STORES:
        try:
            if time.monotonic() >= deadline:
                raise TimeoutError(store)
            held.append((store, count[store](said, deadline)))
        except (OSError, sqlite3.Error):
            held.append((store, None))
    return Remains(said, tuple(held), UNTOUCHED)


class MoveClaim(_Verb):
    def __call__(self, claim_id: str, *, area: str = "", person: str = "",
                 trace_id: str) -> Acted:
        """Append the claim (source unchanged) to the area's or person's note and strike it where it stood.

        A line already there is not written twice, so a rerun finishes a half-done move."""
        at = self._notes.locate(claim_id)
        path, heading = self._notes.target(area=area, person=person)
        if path == at.path:
            return Acted(self._notes.view_at(at.path, at.line_no))
        sha, note = self._notes.read(path)
        out, line_no = claimedit.appended(note, claimedit.claim_line(at.text, at.source), heading)
        if out != note:
            self._notes.write(path, out, expect=sha, trace_id=trace_id)
        self._strike(at, f"moved to {path}", trace_id)
        return Acted(self._notes.view_at(path, line_no), trace_id)
