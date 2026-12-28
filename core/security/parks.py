"""The console's side of a parked call (docs/specs/park-resume.md, "One tap, one call").

A task that reaches an Ask in the night parks the exact call: the sentinel writes it to `/audit/parked/<id>.json` and the run goes on. In the
morning the owner's tap runs that one call, once, with no model: the console checks the card against the file, asks the sentinel for a capability
confined to the call, signs the tap (`approvals_store.decide`), and has the agent run it (`core.tools.tapped`); then it asks the sentinel whether the
tap was spent, and only then says what happened.

**THE FILE IS THE TRUTH; THE ROW IS DISPLAY.** The agent writes the state database, so every column of an approval row is its to forge. A row is
trusted for nothing: `differences` compares it with the file field by field before an Allow reaches the sentinel (and `sync` writes the file's own
words back over a row that drifted), and every surface that shows why, what it read, the rule or the age takes them from the file
(`core.views.reads.parked`). A forged row reaches nothing, because the sentinel acts only on a park it filed and a tap it can verify.

**NOTHING HERE READS A CHECKPOINT, `runs` OR `job_runs`.** A park has no run to resume. Those tables are the agent's to write, so a path that read
them for a park would be a path the agent could steer; the tests poison all three and show nothing changes.

**CLOSING COMES ONLY FROM THE OWNER'S ROUTES AND THE SENTINEL'S CLOCK**: the decide route (a deny, or an allow that was spent), the owner's stop, a
task withdrawn. Never `core.runs.cancel`, whose `request` is reached by `_recover_row` on a `cancel_requested_ms` the agent can forge; a closed
file is not filed again, so a forged close would hide a card. Nothing here performs at boot.
"""

from __future__ import annotations

import contextlib
import json
import sqlite3
import threading
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass
from typing import Any

from core.clients import cell as cell_client
from core.db import migrate as migrations
from core.db.events import SqliteEventSink
from core.security import capability as capability_mod
from core.security import decision_mac, gateway_client, previews
from core.tools import tapped
from core.types import Event
from core.util import fingerprint as fingerprint_mod
from core.util import parkfiles
from core.util.parkfiles import Park

__all__ = ["Park", "ParkRefused", "shown_of", "AllowedBy", "open_parks", "for_row", "differences", "check_to_allow", "refile", "sync", "denied_open", "retry_denied_closes", "tap_of",
           "perform_tap", "conclude", "hold", "release", "carry_out", "start", "close_run", "close_task", "close_all_of", "pending_ids", "in_flight", "ALLOWED", "ALLOWED_FAILED", "DID_NOT_RUN",
           "REPORT_MAX"]

#: How much of the agent's report is kept on the card and in the run's log.
REPORT_MAX = 4096

#: What a card says after the owner's tap. The first is never a bare "Done": the sentinel's yes proves it said yes, not that the room ran
#: (the agent can spend the tap and never reach the broker), so it claims no more than the agent's own report.
ALLOWED = "Allowed; the agent reported: "
#: The tap was spent and the step ran into a failure: the card says it was allowed and then failed, never "Allowed" over a raw tool error.
ALLOWED_FAILED = "Allowed, but it failed: "
DID_NOT_RUN = "Did not run: "


class ParkRefused(Exception):
    """An Allow on a morning card that is refused, deciding nothing: `status` and `error` are the route's, `detail` the owner's words."""

    def __init__(self, status: int, error: str, detail: str, **more: Any) -> None:
        super().__init__(detail)
        self.status, self.error, self.detail, self.more = status, error, detail, more

    def body(self) -> dict[str, Any]:
        return {"error": self.error, "detail": self.detail, **self.more}


def open_parks() -> parkfiles.Parks:
    return parkfiles.read_all()


def _field(row: Mapping[str, Any] | sqlite3.Row, key: str) -> Any:
    try:
        return row[key]
    except (KeyError, IndexError):
        return None


def for_row(row: Mapping[str, Any] | sqlite3.Row, parks: parkfiles.Parks | None = None) -> Park | None:
    """The open park this approval row is a card for: the one filed for this run, this call and this fingerprint. Found in the FILES, so the match
    is the sentinel's: no column of the row makes a park, and a row that names no park is an ordinary card."""
    trace, span, sha = _field(row, "trace_id"), _field(row, "span_id"), _field(row, "input_sha256")
    if not (trace and span and sha):
        return None
    for park in (parks or open_parks()).parks:
        if (park.trace_id, park.span_id, park.input_sha256) == (trace, span, sha):
            return park
    return None


def shown_of(park: Park) -> dict[str, Any]:
    """What a morning card shows of its park, taken from the FILE: the sentinel's rule and reason (the model's own account is never kept), what the
    run read, when it parked and when it lapses. `read_something` is true when the run read anything even if the name was lost."""
    return {"rule": park.rule, "reason": park.reason, "tool": park.tool, "parked": {
        "id": park.id, "task": park.task, "plugin": park.plugin, "tool": park.bare_tool, "parked_ms": park.ts_ms,
        "expires_ms": park.expires_ms, "sources": list(park.sources), "read_something": park.read_anything(),
        "runnable": park.input is not None}}


def pending_ids(conn: sqlite3.Connection, parks: parkfiles.Parks | None = None) -> set[int]:
    """The ids of the undecided approval rows an open park is for. THEY ARE NEVER MOOT: the run they belong to has finished, which is the point of a
    parked call, so `_MOOT` and `expire_stale` spare them ("The card follows the file"), and the sentinel's 72 hours is their clock."""
    found = parks or open_parks()
    if not found.parks:
        return set()
    wanted = {(p.trace_id, p.span_id, p.input_sha256) for p in found.parks}
    return {int(r["id"]) for r in conn.execute(
        "SELECT id, trace_id, span_id, input_sha256 FROM approvals WHERE decided_at IS NULL AND trace_id LIKE ?",
        (f"{parkfiles_prefix()}%",)) if (r["trace_id"], r["span_id"], r["input_sha256"]) in wanted}


def parkfiles_prefix() -> str:
    return gateway_client.TASK_LEG_PREFIX


# ----------------------------------------------------------------------------------------------------------------------------------
# row equals file


def _canonical(arguments: Any) -> str:
    try:
        return fingerprint_mod.canonical_json(arguments)
    except (fingerprint_mod.UnfingerprintableInput, TypeError, ValueError):
        return ""


def differences(conn: sqlite3.Connection, row: Mapping[str, Any] | sqlite3.Row, park: Park) -> list[str]:
    """What of this approval row disagrees with the park's file: its `action` (the card's text), `tool`, `rule`, `why` (the row's `reason`),
    `ns`, `cwd`, the digest, the trace and the span, and the stored arguments and the guard's tag over them. EMPTY MEANS THE CARD IS WHAT THE
    SENTINEL PARKED. The preview is read from `approval_previews` (the rendering the card shows), never from a checkpoint."""
    seen = {"tool": _field(row, "tool"), "rule": _field(row, "rule"), "why": _field(row, "reason"), "ns": _field(row, "ns"),
            "cwd": _field(row, "cwd"), "digest": _field(row, "input_sha256"), "trace": _field(row, "trace_id"), "span": _field(row, "span_id")}
    filed = {"tool": park.tool, "rule": park.rule, "why": park.reason, "ns": park.ns, "cwd": park.cwd, "digest": park.input_sha256,
             "trace": park.trace_id, "span": park.span_id}
    off = [name for name in filed if (seen[name] or "") != filed[name]]
    preview = previews.preview_for(conn, park.span_id, park.trace_id)
    if preview is None or preview.get("trace_id") != park.trace_id:
        return [*off, "action"]
    if (preview.get("action") or "") != park.action:
        off.append("action")
    if (preview.get("tool") or "") != park.tool or (preview.get("ns") or "") != park.ns:
        off.append("preview")
    if (preview.get("preview_mac") or "") != park.preview_mac:
        off.append("preview_mac")
    stored = preview.get("arguments")
    try:
        stored = json.loads(stored) if isinstance(stored, str) else stored
    except ValueError:
        stored = None
    if park.input is None or not isinstance(stored, dict) or _canonical(stored) != _canonical(park.input):
        off.append("arguments")
    return off


# ----------------------------------------------------------------------------------------------------------------------------------
# the tap


@dataclass(frozen=True)
class AllowedBy:
    """What an Allow on a morning card was asked: the shape the route reads, so the refusals are one function's and one test's."""

    scope: str | None = None
    amended: bool = False
    postures: bool = False
    answer_here: bool = False
    via: str = "single"


def check_to_allow(conn: sqlite3.Connection, row: Mapping[str, Any] | sqlite3.Row, park: Park, how: AllowedBy) -> None:
    """Refuse, deciding nothing, an Allow that a morning card cannot give. THE OWNER'S RULINGS: no standing yes (`run`, `mark` and `always` are
    refused here, whatever the screen offers), no edit (an edited call is a second digest the sentinel never parked), no bulk (one tap per
    call), and the third answer is for a chat's send. Then the card must be the park's: `differences` is empty and the call can be run from
    the file (its arguments were carried). A deny is not checked at all: a room that could make a card undeniable could keep it on the queue."""
    if how.scope not in (None, "once"):
        raise ParkRefused(400, "bad_scope", "A morning card is for once: it runs this one step and nothing after it, and offers no standing yes.")
    if how.amended:
        raise ParkRefused(400, "bad_amendment", "A morning card cannot be edited: it runs exactly the step the sentinel kept.")
    if how.postures or how.answer_here:
        raise ParkRefused(400, "bad_scope", "That answer belongs to a different kind of card.")
    if how.via != "single":
        raise ParkRefused(400, "bad_scope", "A morning card is decided one at a time: each step is its own tap.")
    if park.input is None:
        raise ParkRefused(409, "unverified", "This step is too large to run from a card. You can deny it.",
                          hint="deny it; the sentinel could not keep its arguments")
    if off := differences(conn, row, park):
        raise ParkRefused(409, "changed", "This card no longer matches what the sentinel kept for it, so nothing was decided.",
                          hint="deny it; the text on the card is not the action", fields=sorted(off))
    if tapped.kept(park.plugin):
        raise ParkRefused(409, "session_ended", tapped.KEPT_SAYS.format(plugin=park.plugin), hint="deny it; its session has closed")


def tap_of(conn: sqlite3.Connection, approval_id: int) -> tapped.Tap | None:
    """The owner's signed decision on this card, as the sentinel wants it presented: read after `decide()` stamped the row. None when it is not whole."""
    row = conn.execute("SELECT id, tool, input_digest, input_sha256, decided_at, decided_mac, decision FROM approvals WHERE id = ?",
                       (approval_id,)).fetchone()
    if row is None or row["decision"] != "approved":
        return None
    digest = str(row["input_digest"] or "") or ("(no arguments)" if row["input_sha256"] else "")
    tap = tapped.Tap(str(row["id"]), digest, str(row["input_sha256"] or ""), str(row["decided_mac"] or ""), str(row["decided_at"] or ""))
    return tap if tap.complete() else None


# ----------------------------------------------------------------------------------------------------------------------------------
# performing, and what the card says afterwards


def perform_tap(park: Park, tap: tapped.Tap, capability: str, *,
                push: Callable[..., dict[str, Any]] | None = None, remote: Callable[[], bool] | None = None,
                here: Callable[..., tapped.Performed] | None = None) -> tapped.Performed:
    """Have the agent run the parked call under the capability the sentinel minted for it. NO CAPABILITY IS A REFUSAL BEFORE ANYTHING IS SENT, on both
    sides: `capability.use("")` is a no-op that would let the standing token stand in. A deployment with a cell pushes to it and NEVER runs the call
    in this process: a call into a room is the agent's, and the console holds the sentinel's standing bearer. On a host with no cell this process is
    the agent, as the watch reads are. The arguments are the FILE's, never the row's."""
    if not capability or park.input is None:
        return tapped.Performed(None, "Nothing was run: the call was not given the capability that runs it.")
    if (remote or cell_client.configured)():
        try:
            answer = (push or cell_client.post_perform)(
                park.plugin, park.bare_tool, park.input, trace_id=park.trace_id, span_id=park.span_id, ns=park.ns, cwd=park.cwd,
                tap=tap.to_wire(), capability=capability)
        except (cell_client.CellUnavailable, cell_client.CellRefused) as exc:
            return tapped.Performed(None, f"The agent could not take this: {exc}")
        data = answer.get("data")
        return tapped.Performed(data) if isinstance(data, dict) else tapped.Performed(
            None, str(answer.get("says") or "The agent answered with nothing."))
    with capability_mod.use(capability):
        return (here or tapped.perform_here)(park.plugin, park.bare_tool, park.input, trace=park.trace_id, span=park.span_id, ns=park.ns,
                                             cwd=park.cwd, tap=tap)


def _report(performed: tapped.Performed) -> str:
    if performed.data is not None:
        try:
            said = json.dumps(performed.data, ensure_ascii=False, sort_keys=True)
        except (TypeError, ValueError):
            said = str(performed.data)
    else:
        said = performed.says or "nothing"
    return " ".join(said.split())[:REPORT_MAX]


def hold(park_id: str) -> bool:
    """Take a park while a tap on it is being carried out: `sync` leaves it alone and a second tap meets 'already being run'. False if held."""
    with _LOCK:
        if park_id in _HELD:
            return False
        _HELD.add(park_id)
        return True


def release(park_id: str) -> None:
    with _LOCK:
        _HELD.discard(park_id)


def carry_out(db_path: Any, park: Park, approval_id: int, tap: tapped.Tap | None, capability: str, *,
              push: Callable[..., dict[str, Any]] | None = None, remote: Callable[[], bool] | None = None,
              here: Callable[..., tapped.Performed] | None = None, settle: Callable[..., gateway_client.Settled] | None = None,
              close: Callable[..., bool] | None = None, release_session: Callable[[list[str]], Any] | None = None) -> str:
    """The rest of an Allow, after the decision: the agent runs the step, then `conclude` asks the sentinel and says what happened. THE SENTINEL IS
    ASKED EVEN WHEN THE AGENT FAILED OR IS GONE: an agent that answers 'failed' still holds a live capability until the settle revokes it, and
    the settle is what says whether the tap was spent. Releases the hold in the end. Returns the card's words."""
    try:
        with contextlib.closing(migrations.connect(db_path)) as conn:
            if tap is None:
                performed = tapped.Performed(None, "The tap on this card could not be read back, so nothing was sent.")
            else:
                try:
                    performed = perform_tap(park, tap, capability, push=push, remote=remote, here=here)
                except Exception as exc:                                  # noqa: BLE001
                    performed = tapped.Performed(None, f"The step stopped on an error ({type(exc).__name__}).")
            return conclude(conn, park, approval_id, performed, settle=settle, close=close, release=release_session)
    finally:
        release(park.id)


def start(db_path: Any, park: Park, approval_id: int, tap: tapped.Tap | None, capability: str) -> None:
    """Carry the tap out on a thread of its own: the owner's request is answered when the decision is made, not when the step ends."""
    threading.Thread(target=carry_out, args=(db_path, park, approval_id, tap, capability), name=f"park-{park.id[-8:]}", daemon=True).start()


@contextlib.contextmanager
def in_flight(park_id: str) -> Iterator[bool]:
    """Hold a park while its tap is being performed, so `sync` does not file a second card for it between the decision and the settle. False when
    another tap already holds it."""
    with _LOCK:
        taken = park_id not in _HELD
        if taken:
            _HELD.add(park_id)
    try:
        yield taken
    finally:
        if taken:
            with _LOCK:
                _HELD.discard(park_id)


_HELD: set[str] = set()
_LOCK = threading.Lock()


def conclude(conn: sqlite3.Connection, park: Park, approval_id: int, performed: tapped.Performed | None, *,
             settle: Callable[..., gateway_client.Settled] | None = None, close: Callable[..., bool] | None = None,
             release: Callable[[list[str]], Any] | None = None) -> str:
    """Say what happened, in the right order: the sentinel is asked first (`/parks/settle` revokes the capability and takes the tap back),
    and only its answer decides the words. `performed` is None when the agent was never reached (a crash recovery). Returns
    the card's words.

    * spent: "Allowed; the agent reported: …" ("Allowed, but it failed: …" on an error; "Allowed; no report" after a crash);
      the park closes,
      one `tool_call` event (cut to 4 KB) is written and the task's session released. Never a bare "Done": the sentinel's
      yes is not proof the room ran.
    * not spent: "Did not run: …". The park stays open and the card comes back (`sync`); this tap is gone.
    * not known: nothing is closed and the next `sync` settles it."""
    settled = (settle or gateway_client.settle_park)(park.id, str(approval_id))
    if settled.spent is True:
        failed = performed is not None and performed.data is None
        words = "Allowed; no report reached the console." if performed is None else (ALLOWED_FAILED if failed else ALLOWED) + _report(performed)
        (close or gateway_client.close_park)(park.id, "allowed")
        _write_event(conn, park, words, status="error" if failed else "ok")
        (release or gateway_client.release_grants)([f"session:task:{park.task}:{park.trace_id}"])
    elif settled.spent is False:
        words = DID_NOT_RUN + (_report(performed) if performed is not None else "the agent did not answer")
    elif settled.gone:
        words = "This card is no longer waiting: it was closed first."
    else:
        words = "The sentinel could not be asked whether this ran; the card stays until it can."
    _say(conn, approval_id, words)
    if settled.spent is False:
        with _LOCK:                          # this tap is over: the card may come back now
            _HELD.discard(park.id)
        sync(conn)
    return words


def _say(conn: sqlite3.Connection, approval_id: int, words: str) -> None:
    """The card's words, on the decided row beside the owner's own reason (history reads them there)."""
    with conn:
        conn.execute("UPDATE approvals SET decided_reason = ? WHERE id = ? AND decided_at IS NOT NULL",
                     (words[:REPORT_MAX + 64], approval_id))


def _write_event(conn: sqlite3.Connection, park: Park, words: str, *, status: str = "ok") -> None:
    """One `tool_call` event on the run's trace, under a span of its own: the run's log says what the tap did, cut to 4 KB. The row that carries
    the parked call keeps its `parked` status; this is the later fact."""
    with contextlib.suppress(sqlite3.Error):
        SqliteEventSink(conn).emit(Event(
            trace_id=park.trace_id, span_id=f"{park.span_id}:tap", kind="tool_call", tool=park.tool, ns=park.ns, allowed=1, status=status,
            input_summary=park.action[:240], says=words[:REPORT_MAX], tool_input=park.input or {}))


# ----------------------------------------------------------------------------------------------------------------------------------
# sync: the file makes the card, the row follows


def refile(conn: sqlite3.Connection, park: Park) -> int:
    """File a pending approval row for this park from the FILE's own words, with the rendering the card shows (and the sentinel's tag over it),
    and return its id. The row carries what the file says and nothing the agent chose."""
    with conn:
        cursor = conn.execute(
            "INSERT INTO approvals (trace_id, span_id, ns, tool, rule, reason, requested_at, input_digest, input_sha256, cwd) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (park.trace_id, park.span_id, park.ns, park.tool, park.rule, park.reason, park.ts_ms, " ".join(park.action.split())[:240],
             park.input_sha256, park.cwd))
        _write_preview(conn, park)
    return int(cursor.lastrowid)


def _write_preview(conn: sqlite3.Connection, park: Park) -> None:
    previews.record_preview(conn, span_id=park.span_id, trace_id=park.trace_id, preview={
        "kind": "tool_call", "ns": park.ns, "tool": park.tool, "action": park.action, "diff": "",
        "arguments": json.dumps(park.input, ensure_ascii=False) if park.input is not None else None, "preview_mac": park.preview_mac})


def _repair(conn: sqlite3.Connection, row: sqlite3.Row, park: Park) -> None:
    """Write the file's words back over a pending row that drifted (the agent rewrote a column). The match on the digest made it this park's card; the
    columns it shows are the file's."""
    with conn:
        conn.execute("UPDATE approvals SET tool = ?, rule = ?, reason = ?, ns = ?, cwd = ?, input_digest = ? WHERE id = ? AND decided_at IS NULL",
                     (park.tool, park.rule, park.reason, park.ns, park.cwd, " ".join(park.action.split())[:240], row["id"]))
        _write_preview(conn, park)


def _rows_of(conn: sqlite3.Connection, park: Park) -> list[sqlite3.Row]:
    """Every approval row for this park (trace, span, fingerprint), oldest first."""
    return conn.execute(
        "SELECT id, trace_id, span_id, ns, cwd, tool, rule, reason, input_sha256, decided_at, decision, decided_by, decided_via, scope, "
        "decided_mac, amended_json, amended_sha256 FROM approvals WHERE trace_id = ? AND span_id = ? AND input_sha256 = ? ORDER BY id",
        (park.trace_id, park.span_id, park.input_sha256)).fetchall()


def _latest_owned(rows: list[sqlite3.Row], park: Park) -> dict[str, Any] | None:
    """The newest decision the owner's key vouches for (`decision_mac.tapped`); a row nobody tapped, which carries no tag, counts for nothing."""
    owned = [dict(r) | {"arguments": json.dumps(park.input) if park.input is not None else None} for r in rows
             if r["decided_at"] is not None and decision_mac.tapped(dict(r) | {"arguments": json.dumps(park.input)})]
    return max(owned, key=lambda r: r["id"], default=None)


def denied_open(conn: sqlite3.Connection, park: Park) -> bool:
    """The owner denied this park and it is still open at the sentinel: its close did not land. Nothing runs for it, and `retry_denied_closes` closes it."""
    rows = _rows_of(conn, park)
    if any(r["decided_at"] is None for r in rows):
        return False
    latest = _latest_owned(rows, park)
    return latest is not None and latest["decision"] == "denied"


def approved_open(conn: sqlite3.Connection, park: Park) -> bool:
    """The owner allowed this park and it is still open at the sentinel: the step is being carried out, or its result has not been settled yet. Nothing is left for
    the owner to tap, so a read of the night does not draw it as a card to answer; the decided row says it is running."""
    rows = _rows_of(conn, park)
    if any(r["decided_at"] is None for r in rows):
        return False
    latest = _latest_owned(rows, park)
    return latest is not None and latest["decision"] == "approved"


def retry_denied_closes(conn: sqlite3.Connection, *, close: Callable[..., bool] | None = None) -> int:
    """Close, again, every open park the owner denied whose close did not land (the sentinel was down at the tap). Only that: it files no card, settles no
    allow and runs nothing, so a read of the night may call it. Returns how many the sentinel confirmed closed. NEVER RAISES."""
    closed = 0
    with contextlib.suppress(Exception):
        for park in open_parks().parks:
            with _LOCK:
                if park.id in _HELD:
                    continue
            if denied_open(conn, park) and (close or gateway_client.close_park)(park.id, "denied"):
                closed += 1
    return closed


def sync(conn: sqlite3.Connection, *, settle: Callable[..., gateway_client.Settled] | None = None,
         close: Callable[..., bool] | None = None) -> list[int]:
    """At each ingest: every open park has a pending card, and a card that drifted is made the file's again. Returns the ids filed.

    * A pending row for the park (trace, span, digest) stays, repaired from the file if it differs.
    * No pending row and no owner decision (only one with the door's tag counts, `decision_mac.tapped`): the card comes back from the file.
    * An owner-approved row with the park still open and no tap in flight (the console died before the settle): the sentinel is asked;
      spent closes the park ("Allowed; no report"), unspent files the card again. Never re-run at boot.
    * A denied decision with the park still open: the close is retried."""
    filed: list[int] = []
    parks = open_parks().parks
    for park in parks:
        with _LOCK:
            if park.id in _HELD:
                continue
        rows = _rows_of(conn, park)
        pending = [r for r in rows if r["decided_at"] is None]
        if pending:
            for row in pending:
                if differences(conn, row, park):
                    _repair(conn, row, park)
            continue
        latest = _latest_owned(rows, park)
        if latest is not None and latest["decision"] == "denied":
            (close or gateway_client.close_park)(park.id, "denied")
            continue
        if latest is not None and latest["decision"] == "approved":
            settled = (settle or gateway_client.settle_park)(park.id, str(latest["id"]))
            if settled.spent is True:
                (close or gateway_client.close_park)(park.id, "allowed")
                _say(conn, int(latest["id"]), "Allowed; no report reached the console.")
                _write_event(conn, park, "Allowed; no report reached the console.")
                continue
            if settled.spent is None and not settled.gone:
                continue                       # the sentinel could not be asked: leave it for the next sync
        filed.append(refile(conn, park))
    return filed


# ----------------------------------------------------------------------------------------------------------------------------------
# closing: the owner's routes only


def close_all_of(parks: list[Park], reason: str, *, close: Callable[..., bool] | None = None) -> int:
    """Close these parks through the sentinel. Returns how many it confirmed."""
    return sum(1 for park in parks if (close or gateway_client.close_park)(park.id, reason))


def close_run(trace_id: str, reason: str = "stopped", *, close: Callable[..., bool] | None = None) -> int:
    """The owner stopped a run: its parks close with it."""
    return close_all_of([p for p in open_parks().parks if p.trace_id == trace_id], reason, close=close)


def close_task(task: str, reason: str = "withdrawn", *, close: Callable[..., bool] | None = None) -> int:
    """The owner removed or switched off a task: its parks close with it, so a tap that raced it meets 'no open park'."""
    return close_all_of([p for p in open_parks().parks if p.task == task], reason, close=close)
