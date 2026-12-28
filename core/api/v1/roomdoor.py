"""The calls the room makes to the door.

FOLDING THE GUARD'S LEDGER. `/audit` is mounted in the door and the guard only, so until it is folded a held tool call has no `approvals` row.

FILING A STANDING TASK. A task the owner's assistant writes from a chat lives on the `policy` volume, which the room mounts read-only and only the
door writes: a task file the room could write was a task the room could rewrite after the owner switched it on. The room asks
the door to write one, and the door writes a NEW task, off, and refuses a name that exists: editing and removing are the owner's routes, on their
bearer. The fields are named here, so the room cannot choose `allow_cloud`, `manual_approve`, a tier or a handler.

KEEPING A PAGE. `save_report`'s HTML goes to the same documents volume, in the folder of the chat of the turn the capability names, never one the body names.

FILING A REPORT. The reports a long run leaves are on the `documents` volume, which only the door mounts (`datadir.documents_dir`), so the room, which holds none of it, asks the door to file one
for a run's answer. The door decides whether the answer earns a report (`reports.file_if_earned`: a finished interactive answer that stands on tool calls and is long enough), counts those tool
calls from the event log, and takes the run from the capability the call came under, never from the body.

NAMED FOR THE CALLER, NOT THE ROUTER: a module called `courier` would be bound over the `courier` router `_base` exports.
"""

from __future__ import annotations

import contextlib
import threading

from fastapi import Body, HTTPException, Request

from core.api.v1._base import _conn, _writable, courier
from core.proposals import reports as reports_mod
from core.jobs.scheduler import authored as authored_mod
from core.security import audit as audit_mod
from core.security import taskcard
from core.sessions import rail as rail_mod
from core.agent.subagents.tasks import is_task_run

__all__ = ["ingest_the_guards_ledger", "file_a_standing_task", "file_a_report", "keep_a_page"]

#: What the room may say about a task it files. Everything else about the task is the door's or the owner's. `kind` only as `ROOM_KINDS`: a reminder is the one task that is
#: born on and files no card, and it delivers its words to Today as they stand, so a model that could file one could put a page's sentence on the owner's
#: main page every day with no card and nothing saying who wrote it. The owner's own reminder is the New task sheet's, on their bearer. A task
#: the room files is an agent task or a script, and files the card, whatever the model asked for.
ROOM_MAY_SAY = frozenset({"name", "task", "every", "at", "tz", "ns", "max_attempts", "kind"})
ROOM_KINDS = ("", "script")


@courier.post("/courier/ingest")
def ingest_the_guards_ledger(request: Request) -> dict:
    """Fold the guard's new audit lines onto the event log. `_writable`: the fold advances a cursor
    and the request connection is read-only."""
    # 429 rather than waiting: the caller is a turn with a person watching, and the cursor is what
    # makes "the lines keep" true.
    if not audit_mod.INGEST_LOCK.acquire(blocking=False):
        raise HTTPException(status_code=429,
                            detail="an ingest is already running; the lines keep")
    try:
        with contextlib.closing(_writable(request)) as conn:
            return audit_mod.ingest(conn)
    finally:
        audit_mod.INGEST_LOCK.release()


@courier.post("/courier/task", status_code=201)
def file_a_standing_task(request: Request, body: dict = Body(default={})) -> dict:
    """Write one new standing task, switched off, for the room, and file the one card that asks to turn it on. Never an edit: a name that exists is
    refused, so a task the owner enabled cannot be rewritten from here. It cannot file a reminder: that kind is born on with no card, and is the owner's alone."""
    unknown = sorted(set(body) - ROOM_MAY_SAY)
    if unknown or body.get("kind", "") not in ROOM_KINDS:
        raise HTTPException(400, {"error": "unknown_field", "detail": f"the room may not set {', '.join(unknown) or 'that kind'}"})
    # THE CHAT IT WAS MADE IN is the door's to say, from the turn the gateway named for this call and never from the body (the room may not
    # set it): a display link for the chat's Watch page, which decides nothing. A task made in no chat carries none.
    turn = str(getattr(request.state, "turn_trace", "") or "")
    # A TASK CANNOT CREATE ANOTHER TASK: the call of a scheduled job's run, or of a background task a chat started, is refused here whatever the room was offered.
    with contextlib.closing(_conn(request)) as conn:
        if is_task_run(conn, turn):
            raise HTTPException(403, {"error": "task_run", "detail": "a task cannot create another task"})
    chat, title = rail_mod.chat_of(_conn(request), turn)
    link = {"made_in_session": chat, "made_in": rail_mod.made_in_words(title, str(body.get("tz") or ""))} if chat else {}
    try:
        job = authored_mod.create(**body, **link)
    except authored_mod.TaskRefused as exc:
        raise HTTPException(422, {"error": "task_refused", "detail": str(exc)}) from exc
    card = None
    entry = next((e for e in authored_mod.entries() if str(e.get("name")) == job.name), None)
    if entry is not None:
        with contextlib.closing(_writable(request)) as conn:
            card = taskcard.file(conn, entry, by="assistant")
    return {"name": job.name, "when_text": job.when_text, "max_attempts": job.max_attempts, "kind": job.kind, "approval": card}


#: What the room may say about a report: the run's own words and how it ended. The run is the capability's and the file name is the door's.
REPORT_MAY_SAY = frozenset({"question", "output", "status", "interactive", "ns", "model"})
#: The most characters of a run's answer the door files (a model's answer is far shorter; this stops a room filling the volume with one call).
MAX_REPORT_CHARS = 1_000_000
#: Held while the door looks for a run's report and files it, so two calls at once file one.
_FILING = threading.Lock()


@courier.post("/courier/report")
def file_a_report(request: Request, body: dict = Body(default={})) -> dict:
    """File the report for the answer of the run this call is made under, if it earns one: one report a run: a second call writes nothing and answers the slug of the one that stands. `slug` is empty when it does not earn one (a message, a run that did nothing, a paused or failed one)."""
    unknown = sorted(set(body) - REPORT_MAY_SAY)
    if unknown:
        raise HTTPException(400, {"error": "unknown_field", "detail": f"the room may not set {', '.join(unknown)}"})
    words = {key: body.get(key, "") for key in ("question", "output", "status", "ns", "model")}
    if not all(isinstance(value, str) for value in words.values()) or not isinstance(body.get("interactive", False), bool):
        raise HTTPException(422, {"error": "malformed", "detail": "a report is filed from text and one yes or no"})
    if len(words["output"]) > MAX_REPORT_CHARS or len(words["question"]) > MAX_REPORT_CHARS:
        raise HTTPException(413, {"error": "too_long", "detail": "that answer is longer than a report may be"})
    trace = str(getattr(request.state, "turn_trace", "") or "")
    if not trace:
        raise HTTPException(422, {"error": "no_run", "detail": "a report is filed for the run the call is made under, and none was named"})
    # ONE REPORT A RUN: a run's answer is filed once, when it ends, so a second call under the same capability is a room filling the volume. It writes nothing and is answered with the report
    # that stands, so the run keeps its link.
    with _FILING:
        if slug := reports_mod.filed_for(trace):
            return {"slug": slug}
        slug = reports_mod.file_if_earned(_conn(request), trace_id=trace, interactive=bool(body.get("interactive")), **words)
    return {"slug": slug}


@courier.post("/courier/page")
def keep_a_page(request: Request, body: dict = Body(default={})) -> dict:
    """Keep one HTML page in the chat of the turn this call is made under (`reports.save_page`). 422 with the sentence the model is told when it is refused."""
    unknown = sorted(set(body) - {"title", "html"})
    if unknown:
        raise HTTPException(400, {"error": "unknown_field", "detail": f"the room may not set {', '.join(unknown)}"})
    trace = str(getattr(request.state, "turn_trace", "") or "")
    with contextlib.closing(_conn(request)) as conn:
        chat, _ = rail_mod.chat_of(conn, trace)
    try:
        return reports_mod.save_page(chat=chat, trace_id=trace, title=body.get("title"), html=body.get("html"))
    except reports_mod.PageRefused as exc:
        raise HTTPException(422, {"error": "page_refused", "detail": str(exc)}) from exc
