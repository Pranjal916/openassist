"""How a held call is shown, and only that.

`approval_previews` backs "an approval must show the action it is asking about". A `tool_call`
preview is the gateway's full redacted rendering, spooled beside its audit log and folded in here
(migration 050); `note_edit` is legacy with no producer, and a stored row still renders.

Nothing here imports outward: producers reach this module, which depends only on `datadir` and
`types` (an outward import put it in the import cycle). Nothing here is the gate: the fingerprint
that decides a resume is `approvals.input_sha256`, compared in the gateway. This is the
illustration, so every failure is soft: a pause that cannot be rendered must still be recorded.
"""

from __future__ import annotations

import errno
import json
import logging
import re
import sqlite3
import threading
from pathlib import Path

from core import datadir
from core.types import now_ms

__all__ = ["preview_for", "record_preview", "fold_held_call", "held_preview", "show_held", "sweep_held", "private_text", "private_of",
           "held_dir", "HELD_MAX_AGE_MS"]


_log = logging.getLogger(__name__)


def held_dir() -> Path:
    """Where the gateway spools a held call's full action, beside the day's audit log."""
    return datadir.derived("OPENASSIST_AUDIT_DIR", "audit") / "held"


def _forget(path: Path) -> None:
    """Remove one spool file, and never raise.

    The door mounts `/audit` read-only, so in compose this always fails and the gateway's own sweep
    (`HeldSpoolRetention`, `gateway/internal/audit/preview.go`) removes the spool; here it only
    tidies on a host. An escaped error would fail the fold before the commit and lose the card.
    """
    try:
        path.unlink(missing_ok=True)
    except OSError as exc:
        # The read-only mount is the deployment working as designed, once per card: debug. Anything else that keeps a file is a warning.
        _log.log(logging.DEBUG if exc.errno == errno.EROFS else logging.WARNING, "held spool %s kept: %s", path.name, exc)


def preview_for(conn: sqlite3.Connection, span_id: str, trace_id: str | None) -> dict | None:
    """The shown action for one held call in one run, if core recorded one (migrations 034, 050).

    Keyed by `(span_id, trace_id)` (106): call ids repeat across runs, so a caller with no trace gets nothing.
    """
    if not trace_id:
        return None
    row = conn.execute(
        "SELECT span_id, trace_id, kind, ns, path, expected_sha256, why, diff, tool, action, "
        "arguments, preview_mac, private, created_ms FROM approval_previews "
        "WHERE span_id = ? AND trace_id = ?",
        (span_id, trace_id)).fetchone()
    if row:
        return dict(row)
    with _SHOWN_LOCK:
        shown = _SHOWN.get((span_id, trace_id))
    return dict(shown) if shown else None


#: The cards the gateway answered for a mode's holds (`show_held`) that a read-only connection could not store, by (span, trace): the queue
#: reads on one, and its card is still the gateway's. Bounded, oldest out first; the tag is checked on every read as for a stored row.
_SHOWN: dict[tuple[str, str], dict] = {}
_SHOWN_MAX = 1024
_SHOWN_LOCK = threading.Lock()


def show_held(conn: sqlite3.Connection, *, span_id: str, trace_id: str, held: dict | None) -> None:
    """Keep the card the gateway answered for a mode's hold as this call's preview (`held_preview`), where a held call's spool would be: stored
    where the connection can write, and kept in this process either way (`held` None stores the one kept). Never over a preview this run's
    span already has: the tag binds the text to the call, and the door checks it on every read."""
    if held is not None:
        if not (span_id and trace_id and isinstance(held.get("action"), str) and held["action"].strip()):
            return
        if str(held.get("trace_id") or trace_id) != trace_id or str(held.get("span_id") or span_id) != span_id:
            return
        with _SHOWN_LOCK:
            _SHOWN.pop((span_id, trace_id), None)
            _SHOWN[(span_id, trace_id)] = {"span_id": span_id, "trace_id": trace_id, "path": None, "expected_sha256": None, "why": None,
                                           "created_ms": now_ms(), **held_preview(held)}
            while len(_SHOWN) > _SHOWN_MAX:
                _SHOWN.pop(next(iter(_SHOWN)))
    with _SHOWN_LOCK:
        row = _SHOWN.get((span_id, trace_id))
    if row is None:
        return
    try:
        conn.execute(
            "INSERT OR IGNORE INTO approval_previews (span_id, trace_id, kind, ns, path, expected_sha256, why, diff, tool, action, arguments, "
            "preview_mac, private, created_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            tuple(row[k] for k in ("span_id", "trace_id", "kind", "ns", "path", "expected_sha256", "why", "diff", "tool", "action",
                                   "arguments", "preview_mac", "private", "created_ms")))
        conn.commit()
    except sqlite3.Error:
        pass                                                   # a read-only connection (the queue's): the process keeps it


def record_preview(conn: sqlite3.Connection, *, span_id: str, trace_id: str,
                   preview: dict) -> None:
    """Store what a held call would do, for the approval to show.

    `INSERT OR REPLACE`: a retried run re-derives the preview against the note as it is now, and the
    newer one is the truthful one.
    """
    conn.execute(
        "INSERT OR REPLACE INTO approval_previews "
        "(span_id, trace_id, kind, ns, path, expected_sha256, why, diff, tool, action, "
        " arguments, preview_mac, private, created_ms) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (span_id, trace_id, preview.get("kind") or "unknown", preview.get("ns") or "",
         preview.get("path"), preview.get("expected_sha256"), preview.get("why"),
         preview.get("diff") or "", preview.get("tool"), preview.get("action"),
         preview.get("arguments"), preview.get("preview_mac"), preview.get("private"), now_ms()))
    conn.commit()


#: The shapes a span id may have before it becomes a filename. The gateway applies the same bound;
#: this repeats it because the value came through a file on disk.
_SAFE_SPAN = re.compile(r"^[A-Za-z0-9_.:-]{1,128}$")

#: How long a spooled action may sit unclaimed. Normally it lives seconds; one this old means its
#: audit line was never applied (a broken cursor). A pending approval keeps its row; only the illustration goes.
HELD_MAX_AGE_MS = 7 * 24 * 60 * 60 * 1000


def fold_held_call(conn: sqlite3.Connection, span_id: str, trace: str | None,
                    summary: dict) -> None:
    """Move the gateway's spooled full action into `approval_previews`, then try to delete it
    (`_forget`: in the room the gateway's own sweep does).

    A plain read is safe: the gateway publishes the spool by rename before appending the decision's
    audit line, so the file is complete or absent. Absent is ordinary (nothing rendered, or an
    earlier fold removed it). Best effort: a rendering failure must never break the reconciliation.
    """
    if not _SAFE_SPAN.match(span_id or ""):
        return
    path = held_dir() / f"{span_id}.json"
    try:
        raw = path.read_text(encoding="utf-8")
    except OSError:
        return
    try:
        held = json.loads(raw)
    except json.JSONDecodeError:
        # A file we cannot parse is a file nothing will ever use. Removed rather than left
        # to be retried forever on every ingest.
        _forget(path)
        return
    # A spool belongs to the run that wrote it. Call ids repeat across runs and a folded spool can
    # linger up to `HELD_MAX_AGE_MS`, so a file found for a later run may be an earlier run's
    # leftover: neither recorded (the card would show a command never issued) nor removed (only the
    # age-bound sweep decides a file is orphaned).
    spool_trace = str(held.get("trace_id") or "")
    if trace and spool_trace and spool_trace != trace:
        return
    run = trace or spool_trace
    if not run:
        # Every read is scoped to a run (`preview_for`), so a preview with none could never
        # be shown, and recording it would only overwrite the span's row for a run that has one.
        return
    action = held.get("action")
    # The card shows the call the tap binds, and only that one: the approval row keeps the first
    # hold's fingerprint, so a later hold on the same span must not redraw it. Same trace only.
    shown = preview_for(conn, span_id, run)
    if shown is not None and shown.get("trace_id") == run:
        _forget(path)
        return
    if isinstance(action, str) and action.strip():
        record_preview(conn, span_id=span_id, trace_id=run, preview=held_preview(held))
        summary["held_folded"] = summary.get("held_folded", 0) + 1
    _forget(path)


def held_preview(held: dict) -> dict:
    """The `approval_previews` row for a record the gateway rendered for a held call: its spool, or the card `/verdict` answers for a mode's
    hold (`core.security.modeverdict`), which is the same record, so a mode's card and the same call's card in Act are one rendering."""
    return {
        # 'note_edit' shows a diff; this shows the call. Migration 034 put `kind` here for exactly this — a second kind of shown action
        # arriving without a schema change.
        "kind": "tool_call",
        "ns": held.get("ns") or "",
        "tool": held.get("tool") or "",
        "action": held.get("action"),
        "diff": "",
        # The raw arguments, when the gateway spooled them (bounded at its end; absent for oversized input). Stored as the JSON text the
        # spool carried — the edit surface decodes it, and a row without one simply offers no editor.
        "arguments": _argument_text(held.get("input")),
        # The guard's tag over `action` and the fingerprint of the held call, which the door checks before it offers approve.
        "preview_mac": held.get("preview_mac"),
        # A private-data card's From, To and What-leaves, as the one JSON text the tag covers.
        "private": private_text(held),
    }


#: The most lines, labels and bytes a private-data block is kept to. The guard writes at most this much; a spool that carries more is the room's.
_PRIVATE_LINES, _PRIVATE_LINE_BYTES, _PRIVATE_HOST_BYTES = 8, 300, 255


def private_text(held: dict) -> str | None:
    """A held spool's private-data block (`private_match`, `leaves`, `sources`, `host`) as the one JSON text `approval_previews.private` keeps, or
    None for a card with none. Only the keys the guard writes are read, each bounded, so a spool that carries more stores no more; and the text
    is canonical, so what the tag covers (`decision_mac.private_block`) is what is stored."""
    match = held.get("private_match")
    if isinstance(match, dict):
        match = {k: str(match.get(k) or "") for k in ("class", "source", "would", "masked")}
    else:
        match = None
    leaves = _lines(held.get("leaves"))
    sources = _lines(held.get("sources"))
    host = held.get("host")
    host = host[:_PRIVATE_HOST_BYTES] if isinstance(host, str) else ""
    if match is None and not leaves and not sources and not host:
        return None
    return json.dumps({"match": match, "leaves": leaves, "sources": sources, "host": host}, ensure_ascii=False)


def private_of(stored: dict | None) -> dict | None:
    """The private-data block a stored preview keeps, parsed: `{match, leaves, sources, host}`, or None for a card with none or a column that is not
    that JSON. What `decision_mac.preview_tag` is asked to cover and what the card serves are both read through this, so they cannot disagree."""
    text = (stored or {}).get("private")
    if not isinstance(text, str) or not text:
        return None
    try:
        parsed = json.loads(text)
    except ValueError:
        return {"unreadable": True}
    if not isinstance(parsed, dict):
        return {"unreadable": True}
    match = parsed.get("match")
    return {"match": ({k: str(match.get(k) or "") for k in ("class", "source", "would", "masked")} if isinstance(match, dict) else None),
            "leaves": _lines(parsed.get("leaves")), "sources": _lines(parsed.get("sources")),
            "host": parsed["host"][:_PRIVATE_HOST_BYTES] if isinstance(parsed.get("host"), str) else ""}


def is_gap(preview: dict | None) -> bool:
    """Whether a served preview is the card for text this chat can no longer check (`policy.ClassUnchecked`, docs/specs/read-leak.md, "Gaps"): nothing in the call
    matched, but the sentinel cannot say that nothing in it was read. Such a card is Allow once and Deny, and grants nothing."""
    block = (preview or {}).get("private")
    match = block.get("match") if isinstance(block, dict) else None
    return isinstance(match, dict) and match.get("class") == "unchecked"


def _lines(value) -> list[str]:
    """At most `_PRIVATE_LINES` strings, each cut to `_PRIVATE_LINE_BYTES`; anything but a list of strings is nothing."""
    if not isinstance(value, list):
        return []
    return [item[:_PRIVATE_LINE_BYTES] for item in value if isinstance(item, str)][:_PRIVATE_LINES]


def _argument_text(input_map) -> str | None:
    """The spooled raw arguments as stored JSON text, or None when the gateway could not carry them.

    `{}` is carried: a call with no arguments is an input like any other, and the card fingerprints it."""
    if not isinstance(input_map, dict):
        return None
    try:
        return json.dumps(input_map, ensure_ascii=False)
    except (TypeError, ValueError):
        return None


def sweep_held(max_age_ms: int = HELD_MAX_AGE_MS) -> int:
    """Delete spooled actions nothing came to collect. Returns how many went. A host's pass;
    in the room the mount is read-only and the gateway's `SweepHeld` is the one that runs.

    An orphan is the owner's content on disk with nothing left to render it, so it is swept on the
    folding pass rather than by a job somebody must schedule.
    """
    directory = held_dir()
    if not directory.is_dir():
        return 0
    cutoff = now_ms() - max_age_ms
    removed = 0
    for path in directory.glob("*.json"):
        try:
            if path.stat().st_mtime * 1000 < cutoff:
                path.unlink(missing_ok=True)
                removed += 1
        except OSError:
            continue
    return removed
