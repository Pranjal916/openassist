"""The gateway ledger's external anchor: `audit_cursor.head_hash`'s own copy, on a volume the
agent cannot reach, so a rewrite of the ledger OR the SQLite row alone still disagrees with
the other.

Split out of `audit.py` along the ratchet's own seam: reading and writing the anchor FILE is
pure path-and-JSON mechanics with no opinion about what a ledger line means, so it takes a
directory rather than calling `audit_dir()` itself — the one thing that would otherwise make
this module import the file it was split out of.

A NOTE, ONCE ATTACHED, IS NEVER CLEARED BY A READ. `stamp` keeps a file's prior head rather
than blessing a rewrite it just caught (534.1), and `load_or_recover` keeps the fact of an
unreadable file rather than silently starting over (534.2) — both live under the literal
key `"anchor.json"` or the file's own path, and `carried_findings` reports either on every
call. Only `make reset`, dropping the anchor volume, clears either one.

THIS FILE IS STILL ONLY ONE OF THE TWO DURABLE COPIES (553). `write_anchors` is best-effort
and a failed write leaves this file's own copy of a fresh break, or a fresh
`replaced_unreadable`, never written at all. `audit_cursor.broken_kind` is the other copy's
flag, written in the SAME transaction as the cursor's own advance so it is never lost to a
write that only this file's copy depends on — `audit._advance` on a gateway file's row,
`mark_replaced_in_cursor` below on the row keyed by the anchor's own literal name.
`broken_at` is a LINE NUMBER and belongs to the former only; the latter has no line to give
it and leaves the column NULL, using `updated_at` for its own "when" instead. `stamp`,
`disagreements` and `carried_findings` each take that cursor copy as an optional argument
and treat either copy saying "broken" as broken — `read_cursor` is `audit.verify_chain`'s
own way of reading it back.
"""

from __future__ import annotations

import json
import logging
import os
import shutil
import sqlite3
from pathlib import Path

from core.types import now_ms
from core.util import shape
from core.util.fingerprint import sha256_hex

__all__ = ["ANCHOR_DIR_ENV", "ANCHOR_BASENAME", "AnchorUnreadable", "anchor_path",
           "read_anchors", "load_or_recover", "write_anchors", "stamp", "disagreements",
           "anchor_for", "carried_findings", "read_cursor", "mark_replaced_in_cursor",
           "start_from", "CURSOR_DISAGREEMENT"]

_log = logging.getLogger(__name__)

#: Where `web` mounts its own volume for this file (`docker-compose.yml`'s `anchor:` volume,
#: `/anchor`) — the directory the agent has NO mount on at all, unlike `/audit`'s merely
#: read-only one. Unset, this resolves to whatever `directory` the caller passed (the audit
#: dir), which keeps a host instance — one process, one directory — unchanged.
ANCHOR_DIR_ENV = "OPENASSIST_ANCHOR_DIR"

ANCHOR_BASENAME = "anchor.json"

#: The vault custody trail's entry (`core/security/vault_anchor.py`): its key is not a ledger file's path, and
#: a finding on it reads in the trail's own words.
VAULT_TRAIL_KEY = "vault-trail"

#: The literal key a recovery note is filed under — never a real gateway file's path (those
#: are always `str(Path)`, which this is not), so it cannot collide with one in `disagreements`
#: or `anchor_for`.
_RECOVERY_KEY = ANCHOR_BASENAME


class AnchorUnreadable(RuntimeError):
    """`anchor.json` exists but will not parse — corruption or a torn write, never a fresh
    install. 534.2: `read_anchors` used to answer both cases with `{}`, so a reader fell back
    to the agent-writable SQLite cursor with nothing said about it."""


def anchor_path(directory: Path) -> Path:
    named = os.environ.get(ANCHOR_DIR_ENV)
    return (Path(named) if named else directory) / ANCHOR_BASENAME


def read_anchors(directory: Path) -> dict[str, dict]:
    """Every ledger file's last-verified head, or `{}` when nothing has been written yet —
    a fresh install, or a release where the writer's own mount could not take it.

    Raises `AnchorUnreadable` when the file is THERE but will not parse — a different fact
    from absence, and `ingest`/`verify_chain` each answer it rather than reading it as
    "nothing has been written yet". Catches `ValueError` rather than `json.JSONDecodeError`
    alone (553.3): `UnicodeDecodeError` — a `0xff` byte landing in `anchor.json` — IS a
    `ValueError` and is not a `JSONDecodeError`, so the narrower catch let invalid bytes
    raise straight out of this function instead of recovering.
    """
    path = anchor_path(directory)
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise AnchorUnreadable(str(exc)) from exc
    if not isinstance(data, dict):
        raise AnchorUnreadable(f"{path} does not hold a JSON object")
    for key, entry in data.items():
        if not isinstance(entry, dict):
            raise AnchorUnreadable(
                f"{path}: the entry for {key!r} is {type(entry).__name__}, not a JSON object")
    return data


def load_or_recover(directory: Path) -> tuple[dict[str, dict], bool]:
    """`ingest`'s own call: `read_anchors`, except a present-but-invalid file is never
    silently treated as a fresh install (534.2).

    Returns `(anchors, recovered_now)`. `recovered_now` is true exactly on a call that found
    the file unreadable THIS time — `ingest` uses it to also write the fact into its own
    SQLite cursor copy (553.2), because the replacement this function is about to ask
    `write_anchors` to install can itself fail, and a bool only this function can derive
    (whether `read_anchors` just raised) is cheaper and more honest than a caller guessing
    it back out of the returned dict's shape.

    COPIED ASIDE, NEVER RENAMED (553.2): `path` itself is left in place, so a later
    `write_anchors` failure leaves the ORIGINAL unreadable file where the next fold will
    find it and recover it again — a `path.replace` would instead have left nothing at
    `path` at all, and the next fold would then read `{}` (a fresh install) rather than
    retrying the recovery. The copy is named by a content digest, not a timestamp: a
    persistent I/O fault recovers the SAME bytes every fold, and a fresh timestamped file per
    fold would grow the anchor volume without bound — `_quarantine_path` is what makes
    repeated recovery of one fault reuse one file. The dict handed back
    carries a `replaced_unreadable` note under `_RECOVERY_KEY`, which `write_anchors`
    persists into the fresh file — once it succeeds — and `carried_findings` reports from
    then on.
    """
    try:
        return dict(read_anchors(directory)), False
    except AnchorUnreadable as exc:
        path = anchor_path(directory)
        kept_as = _quarantine_path(path)
        if kept_as is not None and not kept_as.exists():
            try:
                shutil.copy2(path, kept_as)
            except OSError:
                kept_as = None
        _log.warning("audit: the ledger anchor at %s was unreadable (%s); copied aside to "
                    "%s (original left in place until the replacement is written) rather "
                    "than silently replaced", path, exc, kept_as)
        return {_RECOVERY_KEY: {"replaced_unreadable": {
            "at": now_ms(), "kept_as": str(kept_as) if kept_as else None,
            "reason": str(exc)}}}, True


def _quarantine_path(path: Path) -> Path | None:
    """The one quarantine copy a given unreadable `anchor.json` gets, named by a digest of
    its own bytes rather than a timestamp: a persistent fault recovers identical bytes every
    fold, and naming by `now_ms()` copied them aside again each time, growing the anchor
    volume without bound. `None` when the bytes themselves cannot even be read, in which case
    there is nothing to name or to copy."""
    try:
        digest = sha256_hex(path.read_bytes())[:16]
    except OSError:
        return None
    return path.with_name(f"{path.name}.unreadable-{digest}")


def stamp(anchors: dict[str, dict], path: Path, lines_read: int, head_hash: str, *,
         break_at: int | None = None, break_kind: str | None = None,
         cursor_break_at: int | None = None, cursor_break_kind: str | None = None) -> None:
    """Record one file's verified head into `anchors`, in place.

    A FOLD THAT DETECTED A BREAK NEVER BLESSES IT (534.1): `break_at`/`break_kind` set means
    THIS pass caught a rewrite, and the file keeps whatever head it last agreed with rather
    than the one just recomputed from the doctored chain — stamping that would be exactly
    what made a caught rewrite read clean again one fold later.

    AND ONCE BROKEN, STAYS BROKEN: a LATER fold that catches nothing new (the cursor already
    caught up to the doctored head on the fold that found it) still carries the prior
    `broken` note forward rather than quietly dropping it — the finding survives every fold
    after the one that made it, not only the next one, until `make reset` drops the volume.

    EITHER COPY (553): `cursor_break_at`/`cursor_break_kind` are THIS file's own prior break
    as `audit_cursor` (`audit._advance`'s columns) durably holds it — not `anchors` itself.
    Without them, a fold whose PREVIOUS break never reached disk (`write_anchors` failed that
    time) starts from an `existing` entry with no `broken` key at all, and if this fold's own
    walk also catches nothing new — the cursor's head already agrees with the still-doctored
    file — both checks below read clean and this call would re-bless the rewritten head,
    548.1's defect one layer down from where it first showed. The cursor's record is what
    lets this fold notice the break even though its own in-memory `anchors` dict never
    learned of it.
    """
    key = str(path)
    existing = anchors.get(key) or {}
    broken = existing.get("broken")
    if break_at is None and broken is None and cursor_break_kind is None:
        anchors[key] = {"file": key, "lines_read": lines_read,
                        "head_hash": head_hash, "updated_at": now_ms()}
        return
    anchors[key] = {
        **existing, "file": key, "updated_at": now_ms(),
        "lines_read": existing.get("lines_read", lines_read),
        "head_hash": existing.get("head_hash", head_hash),
        "broken": broken or {
            "at_line": break_at if break_at is not None else cursor_break_at,
            "detected_at": now_ms(),
            "kind": break_kind or cursor_break_kind,
        },
    }


#: The break kind for a cursor row that disagrees with the anchor file on where to start.
CURSOR_DISAGREEMENT = "cursor-disagreement"


def head_at(file_lines: list[str], count: int) -> str | None:
    """The chain head after the first `count` lines, recomputed from the file itself: the hash
    of the last non-blank line among them, or None when there is none."""
    for line in reversed(file_lines[:count]):
        if line.strip():
            return sha256_hex(line)
    return None


def start_from(entry: dict | None, lines: int, head: str | None, file_lines: list[str]
               ) -> tuple[int, str | None, tuple[int | None, str | None]]:
    """`(lines_read, head, (break_at, break_kind))` an ingest starts a file from.

    THE CURSOR LIVES ON `/data`, which the agent mounts read-write; the anchor file does not.
    Where the anchor names a verified position the walk starts at the EARLIER of the two, so a
    cursor jumped forward (`UPDATE audit_cursor SET lines_read = N+k`) cannot make the lines
    between skip `_apply`. A cursor and anchor that differ on position are NOT a break by
    themselves: one failed best-effort `write_anchors`, or a crash between it and the commit,
    leaves exactly that, and master heals it on the next fold. The break is recorded only when
    the cursor's head disagrees with the chain recomputed from `file_lines` at
    the cursor's OWN `lines_read` (a NULL head beside `lines_read > 0` included, a forged one):
    that is a cursor somebody wrote, not one a fold left behind. A file already `broken` is
    skipped: its anchor is frozen on purpose (534.1). A cursor row holding nothing (a fresh
    database) is not a disagreement."""
    if isinstance(entry, dict) and entry.get("head_hash") and not entry.get("broken"):
        a_lines, a_head = int(entry.get("lines_read") or 0), entry["head_hash"]
        if (lines, head) == (0, None):
            return lines, head, (None, None)
        start = (lines, head) if lines < a_lines else (a_lines, a_head)
        doubt = (None, None) if head == head_at(file_lines, lines) else (min(lines, a_lines) + 1, CURSOR_DISAGREEMENT)
        return start[0], start[1], doubt
    if lines > 0 and head is None:
        return lines, head, (lines, CURSOR_DISAGREEMENT)
    return lines, head, (None, None)


def disagreements(file_anchors: dict[str, dict],
                  cursor_anchors: dict[str, tuple[int, str]],
                  cursor_broken: dict[str, dict] | None = None) -> list[str]:
    """Every file both anchors name, where they say something different.

    The file and the SQLite row are two copies of one fact, stamped in the same fold — a
    difference IS the finding, named by its own message rather than folded into a generic
    chain break.

    SKIPS AN ENTRY CARRYING `broken`: that file's anchor is frozen at its last-verified head
    on purpose (534.1) while the SQLite cursor keeps advancing, so every later call would
    otherwise ALSO read as a disagreement here — a second, unrelated-looking message for the
    one event `carried_findings` already names.

    `cursor_broken` (553) extends that skip to a file whose break the FILE copy never
    learned of — a failed `write_anchors` left the in-memory/on-disk entry looking clean —
    so the durable SQLite twin is what this check must also defer to, the same EITHER-copy
    rule `carried_findings` and `stamp` apply.
    """
    cursor_broken = cursor_broken or {}
    return [f"{Path(k).name}: anchor and cursor disagree" for k, e in file_anchors.items()
           if k in cursor_anchors and not (isinstance(e, dict) and e.get("broken"))
           and not cursor_broken.get(k, {}).get("broken_kind")
           and (int(e.get("lines_read") or 0), e.get("head_hash")) != cursor_anchors[k]]


def carried_findings(file_anchors: dict[str, dict],
                     cursor_broken: dict[str, dict] | None = None) -> list[str]:
    """Every note a past fold left that stays reported from then on: a detected rewrite
    (`broken`, 534.1) or an unreadable file this fold already replaced (`replaced_unreadable`,
    534.2). Neither clears itself — only `make reset` does, by dropping the anchor volume.

    EITHER COPY (553): `cursor_broken` is `audit_cursor`'s own `broken_kind` (plus `broken_at`
    or `updated_at`, whichever that row uses) keyed by file — the literal `anchor.json` name
    for a replaced-unreadable note — the durable SQLite twin of this same fact written by
    `audit._advance` or `mark_replaced_in_cursor` in the same transaction as the cursor's own
    advance. A key present there but not in `file_anchors` — or present in both but missing
    the note on the file side — still reports: the file copy is the trusted one when it has
    the note, the cursor copy is what survives a fold whose `write_anchors` call is the one
    that failed.
    """
    cursor_broken = cursor_broken or {}
    out: list[str] = []
    for key in sorted(set(file_anchors) | set(cursor_broken)):
        entry = file_anchors.get(key)
        entry = entry if isinstance(entry, dict) else {}
        cursor_entry = cursor_broken.get(key) or {}

        broken = entry.get("broken")
        if not broken and cursor_entry.get("broken_kind") not in (None, "replaced_unreadable"):
            broken = {"at_line": cursor_entry.get("broken_at"), "detected_at": None}
        if isinstance(broken, dict):
            # Omit the "on <when>" clause when the durable finding comes only from SQLite:
            # that copy carries no timestamp, and synthesizing one as `None` read as the
            # literal word "None" in an operator-facing message.
            detected_at = broken.get("detected_at")
            when = f" on {detected_at}" if detected_at is not None else ""
            if key == VAULT_TRAIL_KEY:
                out.append(f"vault.jsonl: the custody trail was {broken.get('kind')} at line "
                           f"{broken.get('at_line')}{when} (lines an earlier fold anchored are gone or "
                           f"changed) and the anchor still carries it")
                continue
            out.append(f"{Path(key).name}: a rewrite was detected at line "
                       f"{broken.get('at_line')}{when} and the anchor still carries it")

        replaced = entry.get("replaced_unreadable")
        if not replaced and key == _RECOVERY_KEY and cursor_entry.get("broken_kind") == (
                "replaced_unreadable"):
            # `updated_at`, not `broken_at`: this row never gets a `broken_at` — that column
            # is a LINE NUMBER on a gateway file's row, and this one has no line to give it.
            replaced = {"at": cursor_entry.get("updated_at"), "kept_as": None}
        if isinstance(replaced, dict):
            out.append(f"{ANCHOR_BASENAME}: was unreadable and was replaced on "
                       f"{replaced.get('at')} (the old copy kept as "
                       f"{replaced.get('kept_as')}) — verify nothing else changed")
    return out


def anchor_for(file_anchors: dict[str, dict], cursor_anchors: dict[str, tuple[int, str]],
              key: str) -> tuple[int, str]:
    """The anchor `verify_chain` checks a file's recomputed head against — the FILE entry
    when one names this key, else the SQLite one, which is `disagreements`'s own preference
    restated at the point a single file is walked."""
    entry = file_anchors.get(key)
    if entry:
        return int(entry["lines_read"]), entry["head_hash"]
    return cursor_anchors.get(key, (0, ""))


def write_anchors(directory: Path, anchors: dict[str, dict]) -> None:
    """Best-effort: logged and swallowed on failure, never raised — see this module's own
    header for why a second copy of an already-durable fact must not take `ingest` down."""
    path = anchor_path(directory)
    try:
        shape.ensure_folder(path.parent)
        temp = path.with_suffix(".json.tmp")
        temp.write_text(json.dumps(anchors, indent=2, sort_keys=True), encoding="utf-8")
        temp.chmod(0o600)   # the console's alone (`deploy/uids.table`): no group bit
        temp.replace(path)
    except OSError as exc:
        _log.warning("audit: the ledger anchor at %s could not be written (%s); "
                    "audit_cursor.head_hash is still this fold's durable record of the "
                    "head, and a reader that finds no anchor file falls back to it", path, exc)


def read_cursor(conn: sqlite3.Connection) -> tuple[dict[str, tuple[int, str]], dict[str, dict]]:
    """`audit_cursor`'s own two anchors, shaped for `disagreements`/`carried_findings`: the
    head each file last agreed with, and the EITHER-copy break (553) `audit._advance` or
    `mark_replaced_in_cursor` wrote beside it. Swallows `sqlite3.Error` — a cursor table that
    cannot be read is the same as one holding nothing, not a reason to fail verification.

    `cursor_broken`'s `updated_at` is `mark_replaced_in_cursor`'s own row's "when" (that row
    never gets a `broken_at`, which is a line number elsewhere); `carried_findings` reads it
    only for the `replaced_unreadable` case, never for a rewrite's `at_line`."""
    cursor_anchors: dict[str, tuple[int, str]] = {}
    cursor_broken: dict[str, dict] = {}
    try:
        for row in conn.execute(
                "SELECT file, lines_read, head_hash, broken_at, broken_kind, updated_at "
                "FROM audit_cursor"):
            if row[2] is not None:
                cursor_anchors[row[0]] = (int(row[1]), row[2])
            if row[4] is not None:
                cursor_broken[row[0]] = {"broken_at": row[3], "broken_kind": row[4],
                                         "updated_at": row[5]}
    except sqlite3.Error:
        pass
    return cursor_anchors, cursor_broken


def mark_replaced_in_cursor(conn: sqlite3.Connection) -> None:
    """This module's own `replaced_unreadable` note (553.2), durably in SQLite too — keyed
    on the literal anchor name, written the moment `load_or_recover` finds `anchor.json`
    unreadable rather than left to the replacement write, which can fail. `audit._advance`'s
    COALESCE shape: a fold recovering the same still-corrupt file again cannot blank what an
    earlier fold already recorded.

    LEAVES `broken_at` NULL: on a gateway file's row that column is a LINE
    NUMBER (`audit._advance`'s own use); this row is keyed on the literal anchor name
    instead and has no line to give it, so writing a millisecond timestamp into the same
    column would make `broken_at` mean two different units depending which row you read.
    `updated_at`, already set on every write here, is this row's own "when" — read back by
    `carried_findings` instead.
    """
    conn.execute(
        "INSERT INTO audit_cursor (file, lines_read, updated_at, broken_kind) "
        "VALUES (?, 0, ?, ?) "
        "ON CONFLICT(file) DO UPDATE SET updated_at = excluded.updated_at, "
        "broken_kind = COALESCE(audit_cursor.broken_kind, excluded.broken_kind)",
        (ANCHOR_BASENAME, now_ms(), "replaced_unreadable"),
    )
