"""What one turn was handed from memory, and how much of its budget that was.

Read-only. `runs.memory_used` records what each run was handed, one item per claim line (the head of
`MEMORY.md` as one item), and the Read tab lists the turns that were handed any and opens one. The budget is
`memory.digest_bytes`, the most a turn's memory block comes to once the persona and the head are counted
(`core.memory.door`), told in tokens at the loop's four bytes to a token. A claim's text is the owner's own
note, so it is shown; the log of calls (`/memory/access`) keeps none.
"""

from __future__ import annotations

import contextlib
import json

from fastapi import HTTPException, Query, Request

from core.api.v1._base import _conn, router
from core.views import reads
from core.memory import ports as memory_types
from core.memory.factory import service as memory_service

#: The loop's own estimate of a token (`core.compaction.domain.units.estimate_tokens`): four bytes.
BYTES_PER_TOKEN = 4

#: What fills the always-handed share of the budget: the head, a pinned conversation's carried notes, the digest.
_ALWAYS = ("head", "pinned", "digest")


def tokens(nbytes: int) -> int:
    return -(-max(0, nbytes) // BYTES_PER_TOKEN)


def _items(raw: str | None) -> list[dict]:
    try:
        found = json.loads(raw or "[]")
    except ValueError:
        return []
    return [i for i in found if isinstance(i, dict)] if isinstance(found, list) else []


def _label(item: dict) -> str:
    """A label only where the item carries one: `memory_used` records `lineage` for a claim of doubtful origin
    and nothing for the rest, so an item with none is unmeasured, never `own`."""
    return item["lineage"] if item.get("lineage") in ("outside", memory_types.LINEAGE_DERIVED) else ""


def _kind(item: dict) -> str:
    if item.get("reason") in _ALWAYS and not item.get("claim"):
        return "note"
    return "pinned" if item.get("reason") == "pinned" else "claim"


@router.get("/memory/turns")
def memory_turns(request: Request, before: str = Query("", max_length=200), limit: int = Query(30, ge=1, le=100)) -> dict:
    """`{turns: [{run, at, title, turn, session, items, tokens}], next}`: the newest runs that were handed anything
    from memory, with the conversation's title, the turn's number in it and what it was handed. `before` is the `next` of the page before
    (`<start>:<run>` of the last run it read: two runs that began in the same millisecond keep their order across a page's edge), and `next` is null on the last page."""
    started, _, run = before.partition(":")
    if before and not (started.isascii() and started.isdigit() and run):
        raise HTTPException(400, {"error": "bad_cursor", "detail": "before is the next of the page before"})
    # NO CURSOR IS A CURSOR PAST EVERY RUN.
    after = int(started) if before else 1 << 62
    with contextlib.closing(_conn(request)) as conn:
        rows = reads.memory_turn_rows(conn, after=after, run=run, limit=limit + 1)
        more = len(rows) > limit
        rows = rows[:limit]
        turns = []
        for r in rows:
            items = _items(r["memory_used"])
            if not items:
                continue
            turns.append({"run": r["trace_id"], "at": r["started_ts"],
                          "title": reads.session_title(conn, r["conversation_id"]),
                          "turn": reads.turn_number(conn, r["conversation_id"], r["started_ts"]),
                          "session": r["conversation_id"], "items": len(items),
                          "tokens": tokens(sum(int(i.get("bytes") or 0) for i in items))})
    return {"turns": turns, "next": f"{rows[-1]['started_ts']}:{rows[-1]['trace_id']}" if more else None}


@router.get("/memory/turns/{run}")
def memory_turn(request: Request, run: str) -> dict:
    """One turn's memory: `{run, at, title, turn, session, posture, used, cap, always, matched, items}`. `posture` is
    what the session had read when the turn began (memory content, internet content), the sentinel's word for it. `used` and `cap`
    are tokens; `always` and `matched` split `used` into what rides with every turn (the head, the notes a
    pinned conversation carries, and the newest-claims digest an older turn was handed) and what this turn's words matched. Each item is
    `{kind, text, path, label, bytes, match}`: `kind` is `note` (a whole note's head), `pinned` or `claim`;
    `match` is the claim's bm25 score as a share of the turn's best, 1.0 the best, null for an item nothing
    matched; `label` is set only where the claim is of doubtful origin."""
    with contextlib.closing(_conn(request)) as conn:
        r = reads.memory_turn_row(conn, run)
        if r is None:
            raise HTTPException(404, {"error": "no_such_run", "detail": "no run has that id"})
        items = _items(r["memory_used"])
        title = reads.session_title(conn, r["conversation_id"])
        number = reads.turn_number(conn, r["conversation_id"], r["started_ts"])
    best = max((abs(float(i["score"])) for i in items if isinstance(i.get("score"), (int, float))),
               default=0.0)
    shown = [{"kind": _kind(i), "text": str(i.get("claim") or ""), "path": str(i.get("path") or ""),
              "label": _label(i), "bytes": int(i.get("bytes") or 0),
              "match": (round(abs(float(i["score"])) / best, 2)
                        if best and isinstance(i.get("score"), (int, float)) else None)}
             for i in items]
    always = sum(int(i.get("bytes") or 0) for i in items if i.get("reason") in _ALWAYS)
    matched = sum(int(i.get("bytes") or 0) for i in items if i.get("reason") not in _ALWAYS)
    return {"run": run, "at": r["started_ts"], "title": title, "turn": number,
            "session": r["conversation_id"],
            "posture": {"memory": bool(r["posture_memory"]), "internet": bool(r["posture_internet"])},
            "used": tokens(always + matched),
            "cap": tokens(memory_service().caps()["digest_bytes"]), "always": tokens(always),
            "matched": tokens(matched), "items": shown}
