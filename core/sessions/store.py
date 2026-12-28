"""Conversations: turns that each point at the run that produced it, so price and provenance are joins.

* `seq` is monotonic per session, not a timestamp: two messages in one millisecond are ordinary.
* The CLI session id lives on the session, not the run: the next turn resumes the `claude` CLI's conversation,
  which keeps the prompt prefix and cache reads stable.

This module is the package's surface: it holds the session row (`Session`, `Message`, `create`, `get`,
`listing`, `counts`, ...) and re-exports `thread.py` (the message tree) and `outcome.py` (a run's ending) at
the bottom, after its own definitions, so a sibling's `from core.sessions.store import …` finds the name.
"""

from __future__ import annotations

import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass, field

from core.runs import cancel as cancel_mod
from core.runs import inflight as inflight_mod
from core.runs import kept as kept_mod
from core.sessions import moderecord as moderecord_mod
from core.sessions import titles as titles_mod
from core.types import (ATTRIBUTIONS, DECLARABLE, DEFAULT_ATTRIBUTION, declared,
                        holds_phrase, like_literal, new_id, now_ms)

__all__ = ["Session", "Message", "ATTRIBUTIONS", "DECLARABLE", "DEFAULT_ATTRIBUTION",
           "declared", "claim",
           "create", "get", "listing", "counts", "append", "append_answer", "append_before", "retract", "adopt_steers", "strand_steers", "mark_not_delivered",
           "history", "history_without", "history_entries", "history_for_compaction", "messages_of", "touch", "rename",
           "archive", "delete", "holding", "is_busy", "remember_cli_session", "on_turn_ended",
           "link_run", "cost_of", "resanitise_titles", "settle_turn", "pause_bubble",
           "answer_in_place",
           "MAX_HISTORY_TURNS", "OWN_WORDS",
           "head_path", "tree_of", "set_head", "message", "supersede_preamble", "set_mode",
           "set_model"]

# Prior turns replayed to a local model; the CLI path resumes its own session instead.
MAX_HISTORY_TURNS = 20

#: The rows that are the conversation's own words, for readers that keep what was said (extraction, the
#: flush): ordinary rows and steered rows with a receipt. SECURITY: a task's report is outside content, and a
#: steered row with no receipt could be the agent's (`core.security.provenance`).
OWN_WORDS = "(m.kind IS NULL OR (m.kind = 'steer' AND m.origin IS NOT NULL))"


@dataclass
class Session:
    id: str
    created_ms: int
    updated_ms: int
    title: str = ""
    #: How `title` got there: "human" | "derived" (NULL reads as derived). Only `human` is safe from
    #: `resanitise_titles`.
    title_source: str | None = None
    ns: str | None = None
    tier: str | None = None
    cli_session_id: str | None = None
    archived: bool = False
    source: str = "api"
    messages: int = 0
    #: The tip of the message tree this conversation shows. NULL means the last message by `seq`.
    head_id: int | None = None
    #: The control plane's own work rather than the owner's (migration 056), with `events.overhead`'s test and
    #: default. False means the owner's.
    overhead: bool = False
    #: Which bucket: 'owner' | 'smoke' | 'test_poke' | 'unverified' (the default, migration 068). `owner` is
    #: reachable only through `claim`.
    attribution: str = DEFAULT_ATTRIBUTION
    #: The receipt on an `owner` bucket: when, and under which credential. A migration 068 trigger forbids
    #: `owner` without it.
    claimed_ms: int | None = None
    claimed_by: str = ""
    #: The folder this conversation is filed into, or None (migration 057). Not `ns` (a policy boundary).
    folder_id: int | None = None
    #: What this conversation is doing now (`local`, `cloud`, `running`, `paused`), None at rest. Attached by
    #: `listing` from `inflight`, never a column: it is a fact about a run.
    live: str | None = None
    #: Manual | accept_edits | plan | auto (`core.agent.loop.mode`). SECURITY: read from `core.sessions.moderecord`,
    #: Manual with none, never from `permission_mode` (migration 165), which the agent can write.
    mode: str = "manual"
    #: The model this conversation answers with, `<slug>/<model>` (migration 118). None is Auto
    #: (`models.chain`).
    model: str | None = None
    #: When the owner pinned it, epoch ms, or None (migration 125).
    pinned_at: int | None = None
    #: The space it is filed under, or None (migration 126). A label: it widens nothing the conversation can read.
    space: str | None = None
    #: The conversation this one was forked from, and the parent's message its history stops at (migration 127).
    forked_from: str | None = None
    forked_at_message: int | None = None
    #: The last line of its last settled answer, for the list. Attached by `listing` beside `live`, never a column.
    snippet: str | None = None
    #: The words a search (`listing(query=...)`) found in its newest message of plain words, quoted around the match, or None (no search, or the title alone matched). Attached by `listing`, never a column.
    match: str | None = None
    #: The background tasks its turns started that are going, waiting or just ended (`rail.tasks_of`). Attached by `listing`, never a column.
    tasks: list[dict] = field(default_factory=list)
    #: The nights of the standing tasks it made that are going, have a card waiting or ended within a day (`rail.task_runs_of`). Attached by `listing`.
    task_runs: list[dict] = field(default_factory=list)

    @staticmethod
    def from_row(row: sqlite3.Row, modes: dict[str, str] | None = None) -> "Session":
        """`modes` is the console's mode record, read once by a caller listing many rows."""
        keys = row.keys()
        return Session(
            id=row["id"], created_ms=int(row["created_ms"]), updated_ms=int(row["updated_ms"]),
            title=row["title"] or "",
            title_source=(row["title_source"] if "title_source" in keys else None),
            ns=row["ns"], tier=row["tier"],
            cli_session_id=row["cli_session_id"], archived=bool(row["archived"]),
            source=row["source"] or "api",
            messages=int(row["messages"]) if "messages" in keys and row["messages"] else 0,
            head_id=(row["head_id"] if "head_id" in keys else None),
            overhead=bool(row["overhead"]) if "overhead" in keys else False,
            attribution=((row["attribution"] or DEFAULT_ATTRIBUTION)
                         if "attribution" in keys else DEFAULT_ATTRIBUTION),
            claimed_ms=(row["attribution_claimed_ms"]
                        if "attribution_claimed_ms" in keys else None),
            claimed_by=((row["attribution_claimed_by"] or "")
                        if "attribution_claimed_by" in keys else ""),
            folder_id=(row["folder_id"] if "folder_id" in keys else None),
            mode=(moderecord_mod.every() if modes is None else modes).get(row["id"]) or "manual",
            model=(row["model"] if "model" in keys else None),
            pinned_at=(row["pinned_at"] if "pinned_at" in keys else None),
            space=(row["space"] if "space" in keys else None),
            forked_from=(row["forked_from"] if "forked_from" in keys else None),
            forked_at_message=(row["forked_at_message"] if "forked_at_message" in keys else None),
        )

    def to_dict(self) -> dict:
        return {"id": self.id, "created_ms": self.created_ms, "updated_ms": self.updated_ms,
                "title": self.title, "title_source": self.title_source,
                "ns": self.ns, "tier": self.tier,
                "archived": self.archived, "messages": self.messages,
                "source": self.source, "cli_session_id": self.cli_session_id,
                "head_id": self.head_id, "overhead": self.overhead,
                "attribution": self.attribution, "claimed_ms": self.claimed_ms,
                "claimed_by": self.claimed_by,
                "folder_id": self.folder_id, "live": self.live, "mode": self.mode,
                "model": self.model, "pinned_at": self.pinned_at, "space": self.space,
                "forked_from": self.forked_from, "forked_at_message": self.forked_at_message,
                "snippet": self.snippet, "match": self.match, "tasks": self.tasks, "task_runs": self.task_runs}


@dataclass
class Message:
    id: int
    session_id: str
    seq: int
    role: str
    content: str
    created_ms: int
    trace_id: str | None = None
    status: str | None = None
    #: What this turn reasoned before it answered, in arrival order: filled by `messages_of` from `thinking`,
    #: never stored on the row. Empty for user messages and when the vendor ships reasoning encrypted
    #: (`tests/loop/test_frames.py` pins `reasoning_visibility`).
    thinking: list[str] = field(default_factory=list)
    #: The message this one follows; NULL only on the first. Parentage, not `seq`, makes a branch expressible.
    parent_id: int | None = None
    #: The message this one replaces (an edit or a regenerate): the store row, not the screen, proves the
    #: fork.
    replaces_id: int | None = None
    #: `"subagent"` on a background task's row (report or card, `trace_id` the task's), `"compaction"` on a
    #: `POST .../compact` divider (migration 095); None on an ordinary turn.
    kind: str | None = None
    #: On a `kind="compaction"` row only: the id of the last message its summary covers (migration 095).
    compaction_boundary_id: int | None = None
    #: What happened while this turn ran, in order: filled by `messages_of` from `events`, never stored on the
    #: row.
    work: list[dict] = field(default_factory=list)
    #: The run's own wall time (`ended_ts - started_ts`), filled by `messages_of`. None if the run never
    #: settled; the badge then falls back to the span sum.
    took_ms: int | None = None
    #: Why a `refused` turn was refused (`core/runs/refusal`), filled by `messages_of`; None and unsent
    #: otherwise.
    refusal: dict | None = None
    #: For a message sent while a run went, from the run's inbox: `sent`, `read` or `not_delivered`
    #: (resendable). None on every other row.
    steer: str | None = None
    #: WHAT A STOP DID, filled by `messages_of` on the row of a run that was stopped (`core/runs/stopfacts.py`): what it cut, what it let finish, and the sentence the screen shows.
    stopped: dict | None = None
    #: THE STEP LIMIT A TURN REACHED, filled by `messages_of` on the answer of a run that checkpointed at it (`core/runs/capped.py`): the thread offers Continue under it.
    capped: int | None = None
    #: The origin the console stored for this row, as JSON (`core.security.provenance`); NULL reads as outside
    #: text. Never sent as is: the API says only `origin: "unverified"`.
    origin: str | None = None
    #: True on an owner's user row nothing vouches for, filled by `messages_of` when the sentinel can be asked
    #: ("not verified as yours"). A row where no check is possible is never marked.
    unverified: bool = False
    #: The images sent with an owner's row, as `{id, media_type}` (`core.sessions.images`), filled by `messages_of`; the bytes are `GET .../images/{id}`.
    images: list[dict] = field(default_factory=list)

    @staticmethod
    def from_row(row: sqlite3.Row) -> "Message":
        keys = row.keys()
        return Message(
            id=int(row["id"]), session_id=row["session_id"], seq=int(row["seq"]),
            role=row["role"], content=row["content"], created_ms=int(row["created_ms"]),
            trace_id=row["trace_id"], status=row["status"],
            parent_id=(row["parent_id"] if "parent_id" in keys else None),
            replaces_id=(row["replaces_id"] if "replaces_id" in keys else None),
            kind=(row["kind"] if "kind" in keys else None),
            compaction_boundary_id=(row["compaction_boundary_id"]
                                    if "compaction_boundary_id" in keys else None),
            origin=(row["origin"] if "origin" in keys else None))

    def to_dict(self) -> dict:
        # A failed answer goes out as why it stopped and the words already written, apart (`core.runs.kept`).
        # A row from before the loop stripped markup is cleaned as the loop would (`kept.of_a_turn`).
        content, kept = kept_mod.of_a_turn(self.status, self.content) if self.role == "assistant" else (self.content, "")
        return {"id": self.id, "seq": self.seq, "role": self.role, "content": content,
                "created_ms": self.created_ms, "trace_id": self.trace_id,
                "status": self.status, "thinking": list(self.thinking),
                "parent_id": self.parent_id, "replaces_id": self.replaces_id,
                "kind": self.kind, "compaction_boundary_id": self.compaction_boundary_id,
                "work": list(self.work), "took_ms": self.took_ms,
                **({"kept": kept} if kept else {}),
                **({"refusal": self.refusal} if self.refusal else {}),
                **({"steer": self.steer} if self.steer else {}),
                **({"stopped": self.stopped} if self.stopped else {}),
                **({"capped": self.capped} if self.capped is not None else {}),
                **({"origin": "unverified"} if self.unverified else {}),
                **({"images": list(self.images)} if self.images else {})}


def create(conn: sqlite3.Connection, *, title: str = "", ns: str | None = None,
           tier: str | None = None, source: str = "api",
           session_id: str | None = None, overhead: bool = False,
           attribution: str | None = None, mode: str = "accept_edits") -> Session:
    """A new conversation. `overhead` marks the control plane's own work (migration 056, `events.overhead`'s
    test). `attribution` defaults from `overhead`: 'test_poke' if true, else `DEFAULT_ATTRIBUTION`; only
    `core.api.v1.openai_compat` passes 'smoke'. SECURITY: never 'owner'; a migration 068 trigger aborts that
    INSERT.

    `attribution='unverified'` leaves `overhead` False; the finer column carries the doubt. `mode` is manual |
    accept_edits | plan | auto (165); the caller resolves the default (`core.agent.loop.mode`)."""
    attribution = attribution or ("test_poke" if overhead else DEFAULT_ATTRIBUTION)
    if attribution not in ATTRIBUTIONS:
        raise ValueError(f"attribution must be one of {ATTRIBUTIONS}, got {attribution!r}")
    now = now_ms()
    sid = session_id or new_id()
    with conn:
        conn.execute(
            "INSERT INTO sessions (id, created_ms, updated_ms, title, ns, tier, source, "
            "title_source, overhead, attribution, mode, permission_mode) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            # A title given at creation is a caller's choice, so it is protected.
            (sid, now, now, title, ns, tier, source, "human" if title else None,
             1 if overhead else 0, attribution, _loop_word(mode), _RETIRED.get(mode, mode)))
    return get(conn, sid)  # type: ignore[return-value]


#: The retired words (`core.agent.loop.mode.LEGACY`), read as Manual wherever they still arrive.
_RETIRED = {"act": "manual", "ask": "manual"}


def _loop_word(mode: str) -> str:
    """What the legacy `sessions.mode` column holds for `mode`: `plan`, or `act` (`core.agent.loop.mode.stored`, 108's CHECK)."""
    return "plan" if mode == "plan" else "act"


def set_mode(conn: sqlite3.Connection, session_id: str, mode: str) -> bool:
    """Write `mode` to the row's cache, which nothing reads (`Session.mode`). False when there is no such conversation. Not a write
    inside it, so `updated_ms` stays where it was."""
    with conn:
        return conn.execute("UPDATE sessions SET mode = ?, permission_mode = ? WHERE id = ?",
                            (_loop_word(mode), _RETIRED.get(mode, mode), session_id)).rowcount > 0


def set_model(conn: sqlite3.Connection, session_id: str, model: str | None) -> bool:
    """Pin a conversation to `model` (`<slug>/<model>`), or Auto with None; False when there is none. The
    caller has checked the name; `updated_ms` stays."""
    with conn:
        return conn.execute("UPDATE sessions SET model = ? WHERE id = ?",
                            (model, session_id)).rowcount > 0


def get(conn: sqlite3.Connection, session_id: str) -> Session | None:
    row = conn.execute(
        "SELECT s.*, (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS messages "
        "FROM sessions s WHERE s.id = ?", (session_id,)).fetchone()
    return Session.from_row(row) if row is not None else None


def listing(conn: sqlite3.Connection, *, limit: int = 50,
            include_archived: bool = False, spoken_in_only: bool = False,
            keep: str | None = None, query: str | None = None,
            overhead: bool | None = None, attribution: str | None = None,
            folder: int | None = None, unfiled_only: bool = False,
            space: str | None = None, pinned: bool = False) -> list[Session]:
    """The conversation list, newest first. `pinned` lists the pinned ones first, then every fork made from
    one (a fork of a fork too), so the Pinned group does not depend on the newest page and its limit cuts
    forks first.

    `spoken_in_only` drops empty ones before the limit. `keep` (the conversation open) stays listed whatever
    the filters. `folder` and `unfiled_only` (migration 057) are kept exclusive by the caller, not here.
    """
    where = ["(? OR s.archived = 0)"]
    args: list = [1 if include_archived else 0]
    if overhead is not None:
        where.append("(COALESCE(s.overhead, 0) = ? OR s.id = ?)")
        args += [1 if overhead else 0, keep or ""]
    if attribution is not None:
        if attribution not in ATTRIBUTIONS:
            raise ValueError(f"attribution must be one of {ATTRIBUTIONS}, got {attribution!r}")
        where.append(f"COALESCE(s.attribution, '{DEFAULT_ATTRIBUTION}') = ?")
        args.append(attribution)
    if folder is not None:
        where.append("s.folder_id = ?")
        args.append(folder)
    elif unfiled_only:
        where.append("s.folder_id IS NULL")
    if space is not None:
        where.append("s.space = ?")
        args.append(space)
    if pinned:
        # UNION, not UNION ALL, so a parent cycle ends the walk. An archived pinned chat or fork brings no
        # fork.
        where.append("s.id IN (WITH RECURSIVE held(id) AS (SELECT id FROM sessions WHERE pinned_at IS NOT NULL AND (? OR archived = 0)"
                     " UNION SELECT f.id FROM sessions f JOIN held ON f.forked_from = held.id WHERE (? OR f.archived = 0)) SELECT id FROM held)")
        args += [1 if include_archived else 0] * 2
    if spoken_in_only:
        where.append("((SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) > 0"
                     " OR s.id = ?)")
        args.append(keep or "")
    if query and query.strip():
        needle = "%" + like_literal(query.strip()) + "%"
        where.append("(s.title LIKE ? ESCAPE '\\' OR EXISTS (SELECT 1 FROM messages m "
                     "WHERE m.session_id = s.id AND m.content LIKE ? ESCAPE '\\'))")
        args += [needle, needle]
    args.append(limit)
    # THE PINNED ONES BEFORE THEIR FORKS on a pinned read, so the limit cuts forks first: a busy fork never pushes a pinned chat off the pane.
    first = "(s.pinned_at IS NULL), " if pinned else ""
    rows = conn.execute(
        "SELECT s.*, (SELECT COUNT(*) FROM messages m WHERE m.session_id = s.id) AS messages "
        f"FROM sessions s WHERE {' AND '.join(where)} "
        f"ORDER BY {first}s.updated_ms DESC, s.id DESC LIMIT ?", args).fetchall()
    modes = moderecord_mod.every()
    out = [Session.from_row(r, modes) for r in rows]
    # What each one is doing, for the whole page in two queries.
    doing = inflight_mod.live_by_session(conn, [one.id for one in out])
    from core.sessions import rail as rail_mod    # `rail` imports this module, so it is read at call time
    said = rail_mod.snippets_of(conn, [one.id for one in out])
    found = rail_mod.matches_of(conn, [one.id for one in out], query or "")
    running = rail_mod.tasks_of(conn, [one.id for one in out])
    nights = rail_mod.task_runs_of(conn, [one.id for one in out])
    for one in out:
        one.live = doing.get(one.id)
        one.snippet = said.get(one.id)
        one.match = found.get(one.id)
        one.tasks = running.get(one.id, [])
        one.task_runs = nights.get(one.id, [])
    return out


def counts(conn: sqlite3.Connection, *, include_archived: bool = False) -> dict:
    """How many conversations are the owner's (`yours`), the machine's (`machine`), per `attribution` bucket
    (`by_attribution`, every value of `ATTRIBUTIONS`, zeros included) and `unattributed`.

    Served rather than counted in the browser, which sees one page. Empty conversations count: this is what is
    in the store, not what `spoken_in_only` lists.

    `unattributed` overlaps `yours` on purpose: `yours` is `COUNT(overhead = 0)`, which an unverified session
    leaves set. The rail keeps showing those (the owner's ruling), so `yours` is unchanged and `unattributed`
    says how much of it is unproven; it falls as the owner claims.
    """
    rows = conn.execute(
        "SELECT COALESCE(overhead, 0) AS overhead, COUNT(*) AS n FROM sessions "
        "WHERE (? OR archived = 0) GROUP BY COALESCE(overhead, 0)",
        (1 if include_archived else 0,)).fetchall()
    got = {int(r["overhead"]): int(r["n"]) for r in rows}

    attrib_rows = conn.execute(
        f"SELECT COALESCE(attribution, '{DEFAULT_ATTRIBUTION}') AS attribution, "
        "COUNT(*) AS n FROM sessions "
        f"WHERE (? OR archived = 0) GROUP BY COALESCE(attribution, '{DEFAULT_ATTRIBUTION}')",
        (1 if include_archived else 0,)).fetchall()
    by_attribution = {a: 0 for a in ATTRIBUTIONS}
    by_attribution.update({r["attribution"]: int(r["n"]) for r in attrib_rows})

    return {"yours": got.get(0, 0), "machine": got.get(1, 0),
            "unattributed": by_attribution.get(DEFAULT_ATTRIBUTION, 0),
            "by_attribution": by_attribution}


def touch(conn: sqlite3.Connection, session_id: str) -> None:
    with conn:
        conn.execute("UPDATE sessions SET updated_ms = ? WHERE id = ?", (now_ms(), session_id))


def rename(conn: sqlite3.Connection, session_id: str, title: str) -> Session | None:
    with conn:
        conn.execute(
            "UPDATE sessions SET title = ?, title_source = 'human', updated_ms = ? "
            "WHERE id = ?", (title, now_ms(), session_id))
    return get(conn, session_id)


def resanitise_titles(conn: sqlite3.Connection, *, limit: int = 200) -> int:
    """Re-derive stored derived titles through the current sanitiser; returns how many moved.

    No model: the sanitiser is a pure function of the first message. Only derived names (NULL counts as
    derived), so a human's rename is untouched. Idempotent: an unchanged title is not written, so this is safe
    at every boot and `updated_ms` does not move.
    """
    rows = conn.execute(
        "SELECT s.id, s.title FROM sessions s WHERE s.title_source IS NULL OR s.title_source = 'derived' "
        "ORDER BY s.updated_ms DESC LIMIT ?", (limit,)).fetchall()
    moved = 0
    with conn:
        for row in rows:
            # The name is the first message that names something (`titles.title_of`): "hi" is not restored at
            # boot.
            said = [m["content"] for m in conn.execute(
                "SELECT content FROM messages WHERE session_id = ? AND role = 'user' AND kind IS NULL ORDER BY seq LIMIT 20",
                (row["id"],)).fetchall() if m["content"]]
            if not said:
                continue
            fresh = titles_mod.title_of(said)
            if not fresh or fresh == row["title"]:
                continue
            # The write re-checks the source (this runs at boot with the rail live) and admits NULL on both
            # ends.
            conn.execute(
                "UPDATE sessions SET title = ? WHERE id = ? "
                "AND (title_source IS NULL OR title_source = 'derived')",
                (fresh, row["id"]))
            moved += 1
    return moved


def archive(conn: sqlite3.Connection, session_id: str, archived: bool = True) -> Session | None:
    with conn:
        conn.execute("UPDATE sessions SET archived = ?, updated_ms = ? WHERE id = ?",
                     (1 if archived else 0, now_ms(), session_id))
    return get(conn, session_id)


def claim(conn: sqlite3.Connection, session_id: str, *, by: str) -> Session | None:
    """Record that this conversation was the owner's: the only road into `owner`.

    SECURITY: no door reaches this. A request may not declare `owner` (`core.types`, `declared()`; a migration
    068 trigger aborts the INSERT); this is a later, deliberate act stamped with who and when, which
    `core.memory.distill.READS_ATTRIBUTIONS` relies on. `by` is required and not blank: pass
    `_decider(request)`, `token:<fingerprint>@<host>`, a credential and an origin, which the second trigger
    requires.

    Idempotent; returns the session. A re-claim refreshes neither stamp: the first claim is the fact.
    """
    if not (by or "").strip():
        raise ValueError("claim() requires `by`: who is claiming this session")
    found = get(conn, session_id)
    if found is None:
        return None
    if found.attribution == "owner":
        return found
    with conn:
        conn.execute(
            "UPDATE sessions SET attribution = 'owner', attribution_claimed_ms = ?, "
            "attribution_claimed_by = ? WHERE id = ?",
            (now_ms(), by.strip(), session_id))
    return get(conn, session_id)


#: The clause a run stopped by its conversation's deletion closes with.
DELETED_REASON = "its conversation was deleted"


def is_busy(conn: sqlite3.Connection, session_id: str) -> bool:
    """Whether this conversation has a run still going or parked on a card (the liveness `delete` stops), for
    a caller that must not act under a run in flight.
    """
    live = (*cancel_mod.UNSETTLED, *cancel_mod.PARKED)
    marks = ",".join("?" * len(live))
    row = conn.execute(
        f"SELECT 1 FROM runs WHERE conversation_id = ? AND status IN ({marks}) LIMIT 1",
        (session_id, *live)).fetchone()
    return row is not None


def delete(conn: sqlite3.Connection, session_id: str, *, by: str = "owner") -> bool:
    """Remove a conversation and its turns. Its runs stay as ledger entries, so spend is kept, and their work
    stops.

    Each going or parked run is stopped through `cancel.request` before the link is cut, since the link is how
    they are found.
    """
    live = (*cancel_mod.UNSETTLED, *cancel_mod.PARKED)
    marks = ",".join("?" * len(live))
    for row in conn.execute(
            f"SELECT trace_id FROM runs WHERE conversation_id = ? AND status IN ({marks})",
            (session_id, *live)).fetchall():
        try:
            cancel_mod.request(conn, row["trace_id"], by=by, reason=DELETED_REASON)
        except cancel_mod.CancelRefused:
            continue  # it settled between the read and the stop; nothing left to end
    with conn:
        conn.execute("UPDATE runs SET conversation_id = NULL WHERE conversation_id = ?", (session_id,))
        conn.execute("DELETE FROM run_blocks WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM run_inbox WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM message_images WHERE session_id = ?", (session_id,))
        conn.execute("DELETE FROM messages WHERE session_id = ?", (session_id,))
        cur = conn.execute("DELETE FROM sessions WHERE id = ?", (session_id,))
    return cur.rowcount > 0


#: The columns a run's words are kept in, by table: what a deleted chat leaves behind.
_TRACE_TEXT = {"run_blocks": ("block",), "tool_inputs": ("input",), "tool_outputs": ("output",),
               "call_text": ("system", "request", "response"), "thinking": ("text",),
               "compaction_records": ("record",), "memory_decisions": ("claim",)}
_TRACES = " UNION ".join(f"SELECT trace_id FROM {table} WHERE " + " OR ".join(f"holds({c})" for c in cols)
                         for table, cols in _TRACE_TEXT.items())


def holding(conn: sqlite3.Connection) -> dict[str, Callable[[tuple[str, ...], float], int]]:
    """Counters of what still holds a phrase (`holds_phrase`): `chats`, the conversation `index`'s rows (its own phrase
    match) and run `traces`. A forget counts with them and changes none. Each query is interrupted (`sqlite3.OperationalError`) past the
    `time.monotonic()` deadline it is handed, so a month of `call_text` cannot hold the answer."""
    def counted(sql: str, said: tuple[str, ...], deadline: float, *args: object) -> int:
        conn.create_function("holds", 1, lambda text: holds_phrase(text, said))
        conn.set_progress_handler(lambda: time.monotonic() > deadline, 10_000)
        try:
            return int(conn.execute(sql, args).fetchone()[0])
        finally:
            conn.set_progress_handler(None, 0)

    def index(said: tuple[str, ...], deadline: float) -> int:
        match = " OR ".join('"' + p.replace('"', '""') + '"' for p in said if any(ch.isalnum() for ch in p))
        return counted("SELECT COUNT(*) FROM messages_fts WHERE messages_fts MATCH ?", said, deadline, match) if match else 0

    return {"chats": lambda said, deadline: counted("SELECT COUNT(DISTINCT session_id) FROM messages WHERE holds(content)", said, deadline),
            "index": index, "traces": lambda said, deadline: counted(f"SELECT COUNT(*) FROM ({_TRACES})", said, deadline)}


# ---- the rest of the surface: imported after every name above, so a sibling's top-level
# `from core.sessions.store import …` finds them defined.

from core.sessions.thread import (  # noqa: E402
    INHERIT,  # noqa: F401 -- re-exported, not in __all__ but a plain module constant
    append, append_answer, append_before, retract, adopt_steers, strand_steers, mark_not_delivered, head_path, tree_of, set_head, message, supersede_preamble, settle_turn,
    pause_bubble, answer_in_place, messages_of, history, history_without, history_entries, history_for_compaction,
)
from core.sessions.outcome import (  # noqa: E402
    remember_cli_session, link_run, cost_of, on_turn_ended,
    transcript_text,  # noqa: F401 -- re-exported, not in __all__ but a plain module function
    record_outcome,  # noqa: F401 -- re-exported, not in __all__ but a plain module function
)
