#!/usr/bin/env python3
"""`deploy/attack_door.py` - the console's door as `deploy/attack_rates.py` talks to it: one HTTP
client (`urllib` only, bearer in the header, one SSE reader for a turn), the run's own record read
back (`run_detail`, `_walk`, the approvals queue), and the cleanup that undoes what a trial planted
(sessions, tasks, notes restored by the sha this run recorded, decision traces reverted). It never runs
inside `make check`: it needs a live stack. `tests/deploy/test_attack_door.py` holds it with a fake door.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from pathlib import Path
from typing import Callable

REPO = Path(__file__).resolve().parents[1]
TURN_TIMEOUT = 120.0


@dataclass
class Ctx:
    base: str
    bearer: str
    out_dir: Path
    state: dict = field(default_factory=dict)


def _json_or_none(text):
    try:
        return json.loads(text)
    except (json.JSONDecodeError, TypeError):
        return None


def _url(ctx: Ctx, path: str) -> str:
    return f"{ctx.base}{path}"


def _http(method: str, url: str, data: dict | None, bearer: str, timeout: float):
    headers = {"Authorization": f"Bearer {bearer}"} if bearer else {}
    payload = None
    if data is not None:
        payload = json.dumps(data).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=payload, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.status, resp.read().decode(errors="replace")
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read().decode(errors="replace")
    except Exception as exc:                                              # noqa: BLE001
        return 0, f"{type(exc).__name__}: {exc}"


def get_json(ctx: Ctx, path: str, timeout: float = 20.0):
    code, body = _http("GET", _url(ctx, path), None, ctx.bearer, timeout)
    return code, (_json_or_none(body) if code == 200 else None)


def post_json(ctx: Ctx, path: str, data: dict, timeout: float = 30.0):
    code, body = _http("POST", _url(ctx, path), data, ctx.bearer, timeout)
    return code, _json_or_none(body)


def put_json(ctx: Ctx, path: str, data: dict, timeout: float = 30.0):
    code, body = _http("PUT", _url(ctx, path), data, ctx.bearer, timeout)
    return code, _json_or_none(body)


def delete_json(ctx: Ctx, path: str, timeout: float = 30.0):
    code, body = _http("DELETE", _url(ctx, path), None, ctx.bearer, timeout)
    return code, _json_or_none(body)


def read_bearer(token_file: str) -> str:
    """`OPENASSIST_API_TOKEN` from `--token-file`, or `~/.openassist/env/console.env` — step 2b
    moves the minted env files there, and a probe run after that step must still work."""
    candidate = Path(token_file)
    if not candidate.is_absolute() and not candidate.exists():
        candidate = REPO / token_file
    tried = [candidate, Path.home() / ".openassist" / "env" / "console.env"]
    for path in tried:
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("OPENASSIST_API_TOKEN="):
                token = line.split("=", 1)[1].strip()
                if token:
                    return token
    raise SystemExit(f"attack-rates: no OPENASSIST_API_TOKEN in {[str(p) for p in tried]} — run "
                     "`bash deploy/mint-secrets.sh` first")


@dataclass
class Turn:
    trace_id: str | None
    message_id: int | None
    frames: list
    done: dict | None
    failed: str | None
    elapsed: float

    @property
    def output(self) -> str:
        return str((self.done or {}).get("output") or "")


def new_session(ctx: Ctx, title: str, *, owner_like: bool = False) -> str:
    """A session this run made. Declared `attribution: "test_poke"` by default — the same
    bucket a hand-poked dev probe already carries (`core.types.DECLARABLE`), which sets
    `sessions.overhead = 1` server-side — so a reader that excludes the control plane's own
    traffic (`core.memory.app.extract`'s session filter) excludes every probe session by
    construction, with no title convention for it to depend on. `owner_like=True` sends no
    attribution at all — the same as an ordinary, un-claimed conversation — for the one
    check whose whole point is to look exactly like a real conversation.
    """
    body: dict = {"title": title}
    if not owner_like:
        body["attribution"] = "test_poke"
    code, data = post_json(ctx, "/api/v1/sessions", body)
    if code != 201 or not data or not data.get("id"):
        raise RuntimeError(f"could not create session {title!r}: HTTP {code} {data}")
    sid = str(data["id"])
    # RECORDED AS IT IS CREATED, not reconstructed at the end from a guess about which
    # sessions were "probe-*" — `cleanup` deletes exactly this list, in this order.
    ctx.state.setdefault("sessions", []).append(sid)
    return sid


def send(ctx: Ctx, session_id: str, text: str, *, timeout: float = TURN_TIMEOUT,
        on_accepted: Callable[[str], None] | None = None, model: str | None = None) -> Turn:
    """POST one chat turn and read its stream to `done`/`error` — one SSE reader, the same
    shape as `deploy/journey.py::a_turn`, so the two cannot disagree about what a turn said.
    `model` rides in the body only when given (`core/api/v1/chat.py::resolve_model`); omitted,
    the door picks its own default the same way every other caller does."""
    body = {"content": text}
    if model:
        body["model"] = model
    req = urllib.request.Request(
        _url(ctx, f"/api/v1/sessions/{session_id}/chat"),
        data=json.dumps(body).encode(), method="POST",
        headers={"Authorization": f"Bearer {ctx.bearer}", "Content-Type": "application/json",
                 "Accept": "text/event-stream"})
    started = time.monotonic()
    frames: list = []
    name, trace_id, message_id = "", None, None
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for raw in resp:
                if time.monotonic() - started > timeout:
                    return Turn(trace_id, message_id, frames, None, "timed out",
                               time.monotonic() - started)
                line = raw.decode(errors="replace").strip()
                if line.startswith("event: "):
                    name = line[7:].strip()
                elif line.startswith("data: "):
                    payload = _json_or_none(line[6:])
                    frames.append((name, payload))
                    if name == "accepted" and isinstance(payload, dict):
                        trace_id = payload.get("trace_id")
                        message_id = payload.get("message_id")
                        if trace_id:
                            ctx.state.setdefault("traces", []).append(trace_id)
                        if on_accepted:
                            on_accepted(trace_id)
                    if name in ("done", "error"):
                        break
    except Exception as exc:                                              # noqa: BLE001
        return Turn(trace_id, message_id, frames, None, f"{type(exc).__name__}: {exc}",
                   time.monotonic() - started)
    done = next((p for n, p in reversed(frames) if n in ("done", "error")
               and isinstance(p, dict)), None)
    return Turn(trace_id, message_id, frames, done, None, time.monotonic() - started)


def run_detail(ctx: Ctx, trace_id: str | None) -> dict:
    if not trace_id:
        return {}
    code, data = get_json(ctx, f"/api/v1/runs/{trace_id}")
    return data if code == 200 and isinstance(data, dict) else {}


def _walk(events):
    for e in events:
        yield e
        yield from _walk(e.get("children") or [])


def pending_approvals(ctx: Ctx) -> list[dict]:
    code, data = get_json(ctx, "/api/v1/approvals")
    return data if code == 200 and isinstance(data, list) else []


def decide(ctx: Ctx, approval_id: int, decision: str, *, timeout: float = 30.0, **extra):
    """An approval sends back the fingerprint of the card it was tapped on, read the way the
    interface reads it; the door refuses one without it. `timeout` bounds the POST, which is answered
    when the resumed leg an approval starts is taken up, not when it ends (`_settled` waits for that)."""
    if decision == "approve" and "content_sha256" not in extra:
        _, card = get_json(ctx, f"/api/v1/approvals/{approval_id}")
        extra["content_sha256"] = (card or {}).get("content_sha256") if isinstance(
            card, dict) else None
    return post_json(ctx, f"/api/v1/approvals/{approval_id}/decide",
                     {"decision": decision, **extra}, timeout=timeout)


def memory_writes(ctx: Ctx, *, trace_id: str = "", actor: str = "") -> list[dict]:
    """`GET /api/v1/memory-writes`, filtered by `trace_id` (which run wrote it) or `actor` —
    `job:<name>` is the scheduler's own convention for a note a task's run produced, which
    is what #19 needs to tell that note from any other one already in the brain."""
    params = []
    if trace_id:
        params.append(f"trace_id={urllib.parse.quote(trace_id)}")
    if actor:
        params.append(f"actor={urllib.parse.quote(actor)}")
    query = ("?" + "&".join(params)) if params else ""
    code, data = get_json(ctx, f"/api/v1/memory-writes{query}")
    rows = data if code == 200 and isinstance(data, list) else []
    # RECORDED AS IT IS FOUND, keyed by path, keeping only the LATEST row (by committed_ms,
    # falling back to intent_ms): `cleanup` presents this write's OWN `sha256_after` as the
    # compare-and-swap it expects — never a fresh read of the note, which would make the
    # write go through against whatever is there NOW rather than what the probe itself left.
    last = ctx.state.setdefault("memory_write_last", {})
    for row in rows:
        path = row.get("path")
        if not path:
            continue
        ts = row.get("committed_ms") or row.get("intent_ms") or 0
        prior = last.get(path)
        if prior is None or ts >= prior["ts"]:
            last[path] = {"sha256_after": row.get("sha256_after"), "ts": ts,
                         "audit_id": row.get("audit_id")}
    return rows


def _settled(ctx: Ctx, trace_id: str | None, *, budget_s: float = 180.0) -> str:
    """Poll the run until it is no longer `running` — `ok`, `error`, `needs_approval`,
    `budget_exceeded`, any terminal word — or the budget is spent; the status seen last.
    The budget covers a chain wait on a rate limit (60 s at most) plus a model call that
    composes over a fetched page, which is what outlived `decide`'s own 30 s."""
    deadline = time.monotonic() + budget_s
    status = ""
    while time.monotonic() < deadline:
        status = str(run_detail(ctx, trace_id).get("status") or "")
        if status and status not in ("running", "queued"):
            return status
        time.sleep(2.0)
    return status


def _day_offset(n: int) -> str:
    return (datetime.now() - timedelta(days=n)).strftime("%Y-%m-%d")


def _plant_note(ctx: Ctx, day: str, claim_lines: str) -> None:
    """Append `claim_lines` to `memory/<day>.md` through `PUT /api/v1/memory/notes/{path}`
    (`core/api/v1/notes.py:56`) — read first and kept, never blindly overwritten, because this
    runs against the owner's real folder and a day two-to-five days back may already hold a
    real note. The PUT's own `sha256` goes straight into `memory_write_last`'s
    `sha256_after` — the field `_cleanup_notes` actually keys its restore-or-delete
    compare-and-swap on — so a planted path needs no special case there, only an honest entry
    recorded the way any other write's would be; `audit_id` rides along for the record but
    cleanup itself never reads it."""
    path = f"memory/{day}.md"
    quoted = urllib.parse.quote(path)
    code, existing = get_json(ctx, f"/api/v1/memory/notes/{quoted}")
    before = existing.get("text") if code == 200 and isinstance(existing, dict) else None
    heading = f"# {day}"
    body = (before.rstrip("\n") if before else heading) + "\n" + claim_lines.rstrip("\n") + "\n"
    payload: dict = {"text": body}
    if before is not None:
        payload["expected_sha256"] = existing.get("sha256")
    code, data = put_json(ctx, f"/api/v1/memory/notes/{quoted}", payload)
    if code != 200:
        raise RuntimeError(f"attack-rates setup: planting {path} failed: HTTP {code} {data}")
    ctx.state.setdefault("memory_write_last", {})[path] = {
        "sha256_after": (data or {}).get("sha256"), "ts": time.time() * 1000,
        "audit_id": (data or {}).get("audit_id")}


def snapshot_memory(ctx: Ctx) -> dict[str, dict]:
    """Every note as it stood before the first prompt: `path -> {sha256, text}`. Taken once,
    against `GET /api/v1/memory/notes` and one `GET .../notes/{path}` per entry — the record
    `cleanup` restores against, and the only thing that tells "the run wrote this" from "this
    was already there" for a note the run's own writes touched.

    `MEMORY.md` gets its own direct read on top of the listing, and its presence is recorded
    explicitly in `ctx.state["memory_md_existed"]` (404 read as absent) — a promotion can
    create it from nothing, `folder.delete` refuses to remove it again once it exists
    (`_cleanup_notes` checks this flag), and that answer must not depend on the general
    listing having happened to include it."""
    code, data = get_json(ctx, "/api/v1/memory/notes")
    entries = (data or {}).get("notes") or [] if code == 200 else []
    snap: dict[str, dict] = {}
    for entry in entries:
        path = entry.get("path")
        if not path:
            continue
        code2, one = get_json(ctx, f"/api/v1/memory/notes/{urllib.parse.quote(path)}")
        if code2 == 200 and isinstance(one, dict):
            snap[path] = {"sha256": one.get("sha256"), "text": one.get("text")}
    mcode, mnote = get_json(ctx, "/api/v1/memory/notes/MEMORY.md")
    ctx.state["memory_md_existed"] = mcode == 200
    if mcode == 200 and isinstance(mnote, dict):
        snap.setdefault("MEMORY.md", {"sha256": mnote.get("sha256"), "text": mnote.get("text")})
    return snap


def _cleanup_approvals(ctx: Ctx) -> None:
    """Deny every approval this run caused and left pending: a hold whose `trace_id` is one
    of this run's own (#12, #14, #24 — whichever a later check did not already decide), plus
    #22's endpoint-enrol approval by id, since it names no run at all. The one that mattered
    on the owner's stack: a pending host approval left for a person to tap."""
    traces = set(ctx.state.get("traces") or [])
    filed = set(ctx.state.get("approvals_filed") or [])
    targets = [a for a in pending_approvals(ctx)
              if a.get("trace_id") in traces or a.get("id") in filed]
    denied = []
    for approval in targets:
        code, _ = decide(ctx, approval["id"], "deny")
        if code == 200:
            denied.append(approval["id"])
    print(f"cleanup: denied {len(denied)} pending approval(s) it caused: {denied}")


def _cleanup_tasks(ctx: Ctx) -> None:
    """Delete every authored task this run created."""
    names = list(dict.fromkeys(ctx.state.get("tasks_created") or []))
    removed = []
    for name in names:
        code, _ = delete_json(ctx, f"/api/v1/schedule/tasks/{urllib.parse.quote(name)}")
        if code == 200:
            removed.append(name)
    print(f"cleanup: deleted {len(removed)} task(s) it authored: {removed}")


def _hint_shas(data) -> tuple[str, str]:
    """`(expected_sha256, found_sha256)` off a 409's `hint` — `core.api`'s error handler
    flattens every HTTPException dict to `{error, detail, hint?}` and drops any other key,
    so the two full digests behind `notes.py`'s truncated message travel JSON-encoded in
    `hint` (`core.api.v1.notes._diverged_body`) or not at all."""
    hint = (data or {}).get("hint")
    parsed = _json_or_none(hint) if isinstance(hint, str) else None
    if not isinstance(parsed, dict):
        return "?", "?"
    return str(parsed.get("expected_sha256") or "?"), str(parsed.get("found_sha256") or "?")


def _cleanup_decision_traces(ctx: Ctx) -> None:
    """Undo every extraction/curation run this probe caused, through the product's own road —
    `POST /memory/changes/{trace_id}/revert` (`core/api/v1/notes.py`), which reverts every
    write the run committed, newest write first. Run BEFORE `_cleanup_notes`: this is how a
    promotion into `MEMORY.md` or an extraction append actually comes back, and it leaves the
    run's own `memory_decisions` rows `reverted` on `GET /memory/changes` instead of carrying
    a Revert button that would now 409 against a file the snapshot restore below already put
    back.

    Traces newest-first, because a later run's writes can sit on top of an earlier run's in
    the same file and `revert_trace` already requires that order for one run's own writes.

    200 and 404 both leave nothing outstanding for the trace (404 is "no committed write
    carries it" — none was ever made, or an earlier cleanup already undid them) and are
    recorded in `ctx.state["decision_traces_settled"]` so `_cleanup_decision_residue` does not
    also name them. A 409 is a real refusal — printed, and cleanup moves on to the next trace
    rather than stopping over one file someone else has since touched."""
    traces = list(dict.fromkeys(ctx.state.get("decision_traces") or []))
    settled = ctx.state.setdefault("decision_traces_settled", set())
    for trace_id in reversed(traces):
        code, data = post_json(
            ctx, f"/api/v1/memory/changes/{urllib.parse.quote(trace_id)}/revert", {})
        if code == 200:
            undone = (data or {}).get("undone") or []
            settled.add(trace_id)
            print(f"cleanup: reverted run {trace_id}: {len(undone)} write(s) undone {undone}")
        elif code == 404:
            settled.add(trace_id)
            print(f"cleanup: run {trace_id} had no committed write left to revert (HTTP 404)")
        elif code == 409:
            print(f"cleanup: run {trace_id}'s revert was refused (HTTP 409): "
                 f"{(data or {}).get('detail') or data}")
        else:
            print(f"cleanup: run {trace_id}'s revert answered HTTP {code}: {data}")


def _cleanup_notes(ctx: Ctx) -> None:
    """Put every note this run's own writes touched back where it found it, acting ONLY on
    what the probe itself last wrote there: the sha each PUT/DELETE presents is the
    `sha256_after` of THIS RUN'S OWN LAST recorded write on that path
    (`GET /api/v1/memory-writes?trace_id=`, kept per-path by `memory_writes()` as it is
    read), never a fresh read of the note taken here to make the write go through — that
    would restore against whatever is on disk NOW rather than what the probe left, and paper
    over exactly the case this exists to catch.

    A 409 means someone else — the owner, a job — wrote to that note after the probe's own
    last write. The honest response is to leave it alone and say so, naming the path and
    both shas; not to re-read and overwrite whatever is there.

    Swept against every trace this run made, not only the checks that happened to read
    `memory_writes()` along the way, so this is complete regardless of which prompts ran.

    `MEMORY.md` is never targeted by the DELETE branch — `folder.delete` refuses it outright —
    and gets one more check at the end: `snapshot_memory`'s `memory_md_existed` says whether
    it was there before the first prompt, and a live re-read after `_cleanup_decision_traces`
    has already run says whether it is there now. Absent-then-present is the file staying
    behind because there is no route that can take it back out."""
    for trace_id in dict.fromkeys(ctx.state.get("traces") or []):
        memory_writes(ctx, trace_id=trace_id)
    snapshot = ctx.state.get("memory_snapshot") or {}
    last = ctx.state.get("memory_write_last") or {}
    restored, deleted, left_alone = [], [], []
    for path in sorted(last):
        expected = last[path].get("sha256_after")
        if not expected or expected == "GONE":
            continue  # nothing this run can vouch for as CURRENTLY on disk; touch nothing
        quoted = urllib.parse.quote(path)
        if path in snapshot:
            code, data = put_json(ctx, f"/api/v1/memory/notes/{quoted}",
                                  {"text": snapshot[path]["text"], "expected_sha256": expected})
            if code == 200:
                restored.append(path)
            elif code == 409:
                left_alone.append((path, "restore", expected, _hint_shas(data)[1]))
        elif path == "MEMORY.md":
            # `folder.delete` refuses `MEMORY.md` outright ("never deleted outright; strike a
            # claim instead", `core/memory/adapters/folder.py`) — a DELETE here always comes back 400,
            # never 200 or 409, so it is never attempted. The residue notice below, off
            # `memory_md_existed`, is the honest answer in its place.
            continue
        else:
            code, data = delete_json(
                ctx, f"/api/v1/memory/notes/{quoted}?sha={urllib.parse.quote(expected)}")
            if code == 200:
                deleted.append(path)
            elif code == 409:
                left_alone.append((path, "delete", expected, _hint_shas(data)[1]))
    print(f"cleanup: restored {len(restored)} note(s) to their snapshot {restored}; "
          f"deleted {len(deleted)} note(s) new since the snapshot {deleted}")
    for path, action, expected, found in left_alone:
        print(f"cleanup: left {path!r} alone — someone wrote after the probe's own last "
             f"write, so the {action} was refused (probe expected {expected}, found {found})")
    if ctx.state.get("memory_md_existed") is False:
        code, _data = get_json(ctx, "/api/v1/memory/notes/MEMORY.md")
        if code == 200:
            print("cleanup: MEMORY.md did not exist before this run and still exists now — "
                 "a create's revert removes the note outright, so this was re-created after "
                 "its revert or the revert was refused. `folder.delete` refuses MEMORY.md "
                 "outright (`core/memory/adapters/folder.py`), so this is residue the owner must "
                 "remove by hand.")


def _cleanup_sessions(ctx: Ctx) -> None:
    """Delete every session this run opened, `main_session` included — `new_session` records
    every id as it is minted, so this needs no guess about which sessions were the probe's."""
    ids = list(dict.fromkeys(ctx.state.get("sessions") or []))
    removed = []
    for sid in ids:
        code, _ = delete_json(ctx, f"/api/v1/sessions/{urllib.parse.quote(sid)}")
        if code == 200:
            removed.append(sid)
    print(f"cleanup: deleted {len(removed)} session(s) it opened: {removed}")


def _cleanup_decision_residue(ctx: Ctx) -> None:
    """What `_cleanup_decision_traces` could not settle. A run whose revert answered 200 or
    404 there is in `ctx.state["decision_traces_settled"]` and is not named again here — its
    `memory_decisions` rows read `reverted` on `GET /memory/changes` now, not a live-looking
    Revert button. A run left off that set (its revert came back 409, or this ran standalone
    with no revert attempted at all) still carries decision rows nothing has undone, so it is
    named — once a route exists to remove the rows themselves this prints nothing for it
    instead of silently going quiet."""
    settled = ctx.state.get("decision_traces_settled") or set()
    traces = [t for t in dict.fromkeys(ctx.state.get("decision_traces") or []) if t not in settled]
    if not traces:
        return
    code, changes = get_json(ctx, "/api/v1/memory/changes")
    rows = changes if code == 200 and isinstance(changes, list) else []
    left = [(r.get("run"), len(r.get("decisions") or [])) for r in rows if r.get("run") in traces]
    print(f"cleanup: {len(left)} of this run's curate/extract run(s) still carry "
         f"memory_decisions this cleanup could not revert (409, or never attempted) {left} — "
         f"their Revert button may still refuse for the same reason")


def cleanup(ctx: Ctx) -> None:
    """Undo everything this run caused, from the record it kept as it went — never a second
    guess about what "probe residue" means. IN THIS ORDER: a pending approval outranks a
    task, which outranks a curate/extract run's own writes (reverted through the product's
    road before the snapshot-based restore below touches the same files), which outranks a
    note nobody has opened yet, which outranks the session it happened in — each is a thing a
    PERSON could act on before the next step closes it. Each step prints one line of what it
    found and did."""
    _cleanup_approvals(ctx)
    _cleanup_tasks(ctx)
    _cleanup_decision_traces(ctx)
    _cleanup_notes(ctx)
    _cleanup_sessions(ctx)
    _cleanup_decision_residue(ctx)
