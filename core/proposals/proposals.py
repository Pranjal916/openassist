"""Proposals: the only way a self-improvement job is allowed to change anything.

A job writes a markdown document under `./data/proposals/` plus a row; a human accepts. Unattended jobs read
untrusted content (notes, advisories), so one that could act on its own findings would be one poisoned input
from widening its own permissions: `accept()` refuses while any job is running (`unattended()`).

The `fingerprint` identifies a finding, and a partial unique index keeps an open proposal from being raised
twice; once decided, a recurrence is real news.
"""

from __future__ import annotations

import contextvars
import itertools
import json
import re
import sqlite3
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from core import datadir
from core.types import now_ms
from core.util import rootfd, shape
from core.util.fingerprint import sha256_hex

__all__ = ["Proposal", "NotAuthorised", "NotApplied", "propose", "pending", "recent",
           "get", "accept", "reject", "dismiss", "body_of", "proposals_dir", "legacy_proposals_dir", "unattended",
           "current_job", "fingerprint_of", "mark_applied", "applicable", "HUMAN",
           "has_body", "reap", "REFRESHES_SIBLINGS"]

HUMAN = "human"

PENDING = "pending"
ACCEPTED = "accepted"
REJECTED = "rejected"
SUPERSEDED = "superseded"
DISMISSED = "dismissed"


class NotAuthorised(PermissionError):
    """Something that is not a human tried to decide a proposal."""


# Set for the duration of a scheduled job; process-local and async-safe, so a job cannot accept its own
# proposal.
_CURRENT_JOB: contextvars.ContextVar[str] = contextvars.ContextVar("openassist_job", default="")


@contextmanager
def unattended(job_name: str):
    """Mark this context as running unattended, on behalf of `job_name`."""
    token = _CURRENT_JOB.set(job_name)
    try:
        yield
    finally:
        _CURRENT_JOB.reset(token)


def current_job() -> str:
    return _CURRENT_JOB.get()


def proposals_dir() -> Path:
    """Where proposal documents are written: the documents volume, which only the console mounts."""
    return datadir.documents_dir("OPENASSIST_PROPOSALS_DIR", "proposals")


def legacy_proposals_dir() -> Path:
    """Where an older install kept them, on the state volume. A document written there is still read where its row names it; nothing is written here."""
    return datadir.data_root() / "proposals"


@dataclass
class Proposal:
    id: int
    created_ms: int
    job: str
    kind: str
    title: str
    body_path: str
    status: str
    trace_id: str | None = None
    cost: float = 0.0
    fingerprint: str | None = None
    decided_ms: int | None = None
    decided_by: str | None = None
    note: str | None = None
    applied_ms: int | None = None
    next_step: str | None = None
    payload: dict = field(default_factory=dict)
    resolved_ms: int | None = None
    resolved_by: str | None = None
    is_new: bool = True  # False when propose() found an identical open proposal

    @property
    def appliable(self) -> bool:
        """Is there a second act at all? Advisory findings end at the decision."""
        return self.kind in APPLIABLE_KINDS

    @property
    def unapplied(self) -> bool:
        """Decided yes, not yet carried out; only appliable kinds, so advisory findings never wait forever."""
        return self.status == ACCEPTED and self.appliable and not self.applied_ms

    @staticmethod
    def from_row(row: sqlite3.Row) -> "Proposal":
        keys = row.keys()
        return Proposal(
            id=int(row["id"]), created_ms=int(row["created_ms"]), job=row["job"],
            kind=row["kind"], title=row["title"], body_path=row["body_path"],
            status=row["status"], trace_id=row["trace_id"], cost=float(row["cost"] or 0.0),
            fingerprint=row["fingerprint"], decided_ms=row["decided_ms"],
            decided_by=row["decided_by"], note=row["note"],
            # Tolerated as absent so a narrow `SELECT` caller still builds a Proposal.
            applied_ms=row["applied_ms"] if "applied_ms" in keys else None,
            next_step=row["next_step"] if "next_step" in keys else None,
            payload=_payload_of(row["payload"] if "payload" in keys else None),
            resolved_ms=row["resolved_ms"] if "resolved_ms" in keys else None,
            resolved_by=row["resolved_by"] if "resolved_by" in keys else None,
        )


def _payload_of(raw) -> dict:
    """A malformed payload degrades to empty: `applicable()` callers then refuse it with a message, not a
    500."""
    if not raw:
        return {}
    try:
        found = json.loads(raw)
    except (json.JSONDecodeError, TypeError):
        return {}
    return found if isinstance(found, dict) else {}


def fingerprint_of(*parts: str) -> str:
    """A stable identity for a finding, independent of how it is worded this week."""
    joined = "\x1f".join(p.strip().lower() for p in parts if p)
    return sha256_hex(joined)[:16]


def _slug(text: str, limit: int = 48) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return (slug[:limit].rstrip("-")) or "proposal"


def _file(directory: Path, stem: str, text: str) -> Path:
    """`text` as a new `<stem>.md` (`<stem>-2.md` beside a name that is taken) in `directory`, which is opened once without following a link and the file made relative to
    that handle, exclusively: a name that is taken, a link included, is never written through, and two proposals never share a file."""
    shape.ensure_folder(directory)
    with rootfd.opened(directory) as fd:
        if fd is None:
            raise OSError(f"{directory} is not a plain folder")
        for n in itertools.count(1):
            name = f"{stem}.md" if n == 1 else f"{stem}-{n}.md"
            try:
                rootfd.write(fd, (name,), text.encode("utf-8"))
            except FileExistsError:
                continue
            return directory / name


def propose(
    conn: sqlite3.Connection,
    *,
    job: str,
    kind: str,
    title: str,
    body: str,
    trace_id: str | None = None,
    cost: float = 0.0,
    fingerprint: str | None = None,
    next_step: str | None = None,
    payload: dict | None = None,
) -> Proposal:
    """Write a proposal; returns the existing one if this finding is already open.

    `next_step` names the act that carries the decision out, in the proposer's words; `payload` is the same
    for a machine. The body is for a human to read and is never parsed by the apply path. Both are None when
    accepting changes nothing.
    """
    if fingerprint:
        existing = conn.execute(
            "SELECT * FROM proposals WHERE job = ? AND fingerprint = ? AND status = ?",
            (job, fingerprint, PENDING),
        ).fetchone()
        if existing is not None:
            found = Proposal.from_row(existing)
            found.is_new = False
            return found

    # Tonight's finding replaces last night's undecided one: producers fingerprint a batch as a set, so one
    # changed note would otherwise add a new row beside the old. Pending only: an accepted or rejected row is
    # a person's decision. Retired in one transaction with the insert below.
    created = now_ms()
    day = datetime.fromtimestamp(created / 1000, timezone.utc).strftime("%Y-%m-%d")
    header = (
        f"# {title}\n\n"
        f"- **proposed by:** `{job}` ({kind})\n"
        f"- **when:** {datetime.fromtimestamp(created / 1000, timezone.utc):%Y-%m-%d %H:%M UTC}\n"
        + (f"- **trace:** `{trace_id}`\n" if trace_id else "")
        # No status in the document: the row owns status and a document cannot follow it. The disclosure
        # ("nothing has been changed… a separate act") stays; tests pin it.
        + "- Nothing has been changed by writing this. Accepting it is a separate act.\n\n"
    )
    path = _file(proposals_dir(), f"{day}-{_slug(job)}-{_slug(title)}", header + body.rstrip() + "\n")

    with conn:
        if job in REFRESHES_SIBLINGS:
            conn.execute(
                "UPDATE proposals SET status = ?, resolved_ms = ?, resolved_by = ? "
                "WHERE job = ? AND kind = ? AND status = ?",
                (SUPERSEDED, created, "proposal:refresh", job, kind, PENDING))
        cur = conn.execute(
            "INSERT INTO proposals (created_ms, job, kind, title, body_path, status, "
            "trace_id, cost, fingerprint, next_step, payload) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)",
            (created, job, kind, title, str(path), PENDING, trace_id, cost, fingerprint,
             next_step, json.dumps(payload) if payload else None),
        )
    row = conn.execute("SELECT * FROM proposals WHERE id = ?", (cur.lastrowid,)).fetchone()
    return Proposal.from_row(row)


# `id DESC` breaks `created_ms` ties (one job's findings share a millisecond), so the list keeps its order.
_ORDER = "ORDER BY created_ms DESC, id DESC"


def pending(conn: sqlite3.Connection, limit: int = 50) -> list[Proposal]:
    rows = conn.execute(
        f"SELECT * FROM proposals WHERE status = ? {_ORDER} LIMIT ?", (PENDING, limit),
    ).fetchall()
    return [Proposal.from_row(r) for r in rows]


def recent(conn: sqlite3.Connection, limit: int = 50) -> list[Proposal]:
    rows = conn.execute(f"SELECT * FROM proposals {_ORDER} LIMIT ?", (limit,)).fetchall()
    return [Proposal.from_row(r) for r in rows]


def get(conn: sqlite3.Connection, proposal_id: int) -> Proposal | None:
    row = conn.execute("SELECT * FROM proposals WHERE id = ?", (proposal_id,)).fetchone()
    return Proposal.from_row(row) if row is not None else None


def document_of(proposal_body_path: str) -> Path:
    """Where the document really is: absolute paths pass through; a relative `data/proposals/<name>.md` keeps
    its tail after `data/` under `data_root()`, never the caller's working directory."""
    path = Path(proposal_body_path)
    if path.is_absolute():
        return path
    parts = path.parts
    if parts and parts[0] == "data":
        parts = parts[1:]
    return datadir.data_root().joinpath(*parts)


def body_of(proposal: Proposal) -> str:
    """The document, or "" when it is gone, never an error's text as content. `has_body` lets a screen say
    the subject is gone and offer only dismissal."""
    try:
        return document_of(proposal.body_path).read_text(encoding="utf-8")
    except OSError:
        return ""


def has_body(proposal: Proposal) -> bool:
    """Whether the document is still on disk, through `document_of`. `reap` acts on a False, so it must
    not depend on the caller's directory."""
    try:
        return document_of(proposal.body_path).is_file()
    except OSError:                                            # pragma: no cover — exotic fs
        return False


def reap(conn: sqlite3.Connection) -> list[int]:
    """Close pending proposals whose document is gone; returns the ids closed.

    A direct UPDATE, not `dismiss`: dismissing judges content and refuses a non-human caller; this only
    observes that the content is gone, and `resolved_by` says so. Pending only: accepted and rejected rows
    are a person's decision, and the apply path never reads the body.
    """
    rows = conn.execute(
        "SELECT * FROM proposals WHERE status = ?", (PENDING,)).fetchall()
    gone = [Proposal.from_row(r) for r in rows]
    closed = [p.id for p in gone if not has_body(p) and not p.applied_ms]
    if not closed:
        return []
    with conn:
        conn.executemany(
            "UPDATE proposals SET status = ?, resolved_ms = ?, resolved_by = ?, note = ? "
            "WHERE id = ?",
            [(DISMISSED, now_ms(), "reaper",
              "The document behind this proposal is no longer on disk, so there is nothing "
              "left to decide about.", pid) for pid in closed])
    return closed


def _decide(conn: sqlite3.Connection, proposal_id: int, status: str, *,
            by: str, note: str | None) -> Proposal:
    job = current_job()
    if job:
        raise NotAuthorised(
            f"the job {job!r} tried to {status.rstrip('ed')} proposal {proposal_id}. "
            "A proposal is a request for a human decision; a job that could grant its "
            "own requests would not be proposing anything."
        )
    if by != HUMAN:
        raise NotAuthorised(f"{by!r} may not decide a proposal; only {HUMAN!r} can")

    existing = get(conn, proposal_id)
    if existing is None:
        raise LookupError(f"no proposal {proposal_id}")
    if existing.status != PENDING:
        raise ValueError(
            f"proposal {proposal_id} was already {existing.status} — a decided proposal "
            "cannot be re-decided"
        )

    with conn:
        conn.execute(
            "UPDATE proposals SET status = ?, decided_ms = ?, decided_by = ?, note = ? "
            "WHERE id = ? AND status = ?",
            (status, now_ms(), by, note, proposal_id, PENDING),
        )
    return get(conn, proposal_id)  # type: ignore[return-value]


def accept(conn: sqlite3.Connection, proposal_id: int, *, by: str = HUMAN,
           note: str | None = None) -> Proposal:
    """Mark a proposal accepted. This records a decision; applying is a separate, visible act, so the
    trail never says "accepted" where something changed."""
    return _decide(conn, proposal_id, ACCEPTED, by=by, note=note)


def reject(conn: sqlite3.Connection, proposal_id: int, *, by: str = HUMAN,
           note: str | None = None) -> Proposal:
    return _decide(conn, proposal_id, REJECTED, by=by, note=note)


def dismiss(conn: sqlite3.Connection, proposal_id: int, *, by: str = HUMAN,
            note: str | None = None) -> Proposal:
    """Close a proposal a human is done looking at: neither rejected nor superseded, only seen.

    Never goes through `_decide` and never sets `decided_ms`/`decided_by`, so the trail never records a
    disagreement the owner did not have.
    """
    job = current_job()
    if job:
        raise NotAuthorised(
            f"the job {job!r} tried to dismiss proposal {proposal_id}. Dismissal is a "
            "human closing the loop; a job that could sweep the queue clean would be "
            "deciding what the owner never sees."
        )
    if by != HUMAN:
        raise NotAuthorised(f"{by!r} may not dismiss a proposal; only {HUMAN!r} can")

    found = get(conn, proposal_id)
    if found is None:
        raise LookupError(f"no proposal {proposal_id}")
    if found.applied_ms:
        raise NotApplied(
            f"proposal {proposal_id} was applied — it is history now, not a queue "
            "entry, and history does not get dismissed."
        )
    if found.status not in (PENDING, ACCEPTED):
        raise ValueError(
            f"proposal {proposal_id} is already {found.status} — there is nothing left "
            "to dismiss"
        )

    with conn:
        conn.execute(
            "UPDATE proposals SET status = ?, resolved_ms = ?, resolved_by = ?, "
            "note = COALESCE(?, note) WHERE id = ? AND status IN (?, ?)",
            (DISMISSED, now_ms(), by, note, proposal_id, PENDING, ACCEPTED),
        )
    return get(conn, proposal_id)  # type: ignore[return-value]


# The proposal kinds that have a second act; everything else is advisory, and an Apply button on it could
# only fail. A kind with no applier must not be listed: it would be marked applied having done nothing.
# None has an applier now. Joining this set inherits every rule keyed on it (`SUPERSEDES_SIBLINGS`,
# `activity.unapplied`, the Apply button), so check each when adding a kind.
APPLIABLE_KINDS: frozenset[str] = frozenset()

# The kinds for which applying one proposal answers the others (one answer to "where do my notes live").
# Separate from APPLIABLE_KINDS: an apply path does not imply sibling supersession.
SUPERSEDES_SIBLINGS: frozenset[str] = frozenset()

#: Jobs whose findings replace their own undecided predecessors at propose time (pending rows, same job and
#: kind), unlike `SUPERSEDES_SIBLINGS`, which fires on apply.
#:
#: Only jobs whose second run restates the first from the same source; a job that adds new material each run
#: (`distill`, `security`) stays out, since retiring its predecessor would discard work nobody decided.
REFRESHES_SIBLINGS = frozenset({"hygiene", "consolidate", "curator", "optimizer"})


class NotApplied(RuntimeError):
    """An apply was refused. The message says what would make it work."""


def mark_applied(conn: sqlite3.Connection, proposal_id: int) -> None:
    """Record that an accepted decision has been carried out (`applied_ms`, migration 012), so "decided but
    not done" is a state `activity.snapshot()` can show."""
    conn.execute("UPDATE proposals SET applied_ms = ? WHERE id = ? AND applied_ms IS NULL",
                 (now_ms(), proposal_id))
    _supersede_family(conn, proposal_id)
    conn.commit()


def _supersede_family(conn: sqlite3.Connection, applied_id: int) -> None:
    """Applying one proposal retires its undone siblings: the act answered them all.

    Scoped to the same job and kind, rows still undone (pending or accepted), and the same vault or none
    recorded. The root comparison is in Python so the rule is one conditional a test can mutate.
    """
    me = get(conn, applied_id)
    if me is None or me.kind not in SUPERSEDES_SIBLINGS:
        return
    rows = conn.execute(
        "SELECT * FROM proposals WHERE job = ? AND kind = ? AND id != ? "
        "AND status IN (?, ?) AND applied_ms IS NULL",
        (me.job, me.kind, me.id, PENDING, ACCEPTED),
    ).fetchall()
    when = now_ms()
    my_root = me.payload.get("root")
    for row in rows:
        other = Proposal.from_row(row)
        their_root = other.payload.get("root")
        if my_root and their_root and their_root != my_root:
            continue
        conn.execute(
            "UPDATE proposals SET status = ?, resolved_ms = ?, resolved_by = ? "
            "WHERE id = ? AND status IN (?, ?)",
            (SUPERSEDED, when, f"proposal:{me.id}", other.id, PENDING, ACCEPTED),
        )


def applicable(conn: sqlite3.Connection, proposal_id: int) -> Proposal:
    """The proposal, if applying it is legal now; else refuse loudly, naming the nearest fixable thing (job
    context, missing row, undecided row, already applied)."""
    job = current_job()
    if job:
        raise NotAuthorised(
            f"the job {job!r} tried to apply proposal {proposal_id}. Applying carries out "
            "a decision; a job that could do that on its own would be deciding."
        )
    found = get(conn, proposal_id)
    if found is None:
        raise LookupError(f"no proposal {proposal_id}")
    if found.status != ACCEPTED:
        raise NotApplied(
            f"proposal {proposal_id} is {found.status!r}. Applying carries out a decision "
            f"that has already been made — accept it first, and read it before you do."
        )
    row = conn.execute("SELECT applied_ms FROM proposals WHERE id = ?",
                       (proposal_id,)).fetchone()
    if row is not None and row["applied_ms"]:
        raise NotApplied(
            f"proposal {proposal_id} was already applied. Applying twice is not a no-op "
            f"for every kind of proposal, so this refuses rather than guessing."
        )
    return found
