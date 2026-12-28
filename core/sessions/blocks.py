"""One ordered transcript per conversation: everything a model was sent and said, as provider-neutral blocks.

A run's messages are kept as appended (`Keeper.add`) and replayed next turn (`expand`, via `history_without`).
A block is `{"v", "role", "by", "parts"}`; parts are `text`, `thinking`, `redacted_thinking`, `reasoning`,
`tool_use`, `tool_result`. `to_block`/`to_message` translate the loop's chat shape. A signed thinking part
goes back only to the model in `by`. A user block's `images` are the ids of its images. A user block's `origin` (v2) is the sentinel's receipt
(`core.security.provenance`), never in a prompt. SECURITY: no key is no receipt; a replay reads only
`stored_origin`, never a verdict.

A replay is every block of the questions on the owner's branch, in sequence order, from the newest `snapshot`
(`Keeper.snapshot`), so the prefix moves only at a compaction. An unanswered call is closed on the way out.
"""

from __future__ import annotations

import json
import logging
import sqlite3

from core.security import provenance
from core.sessions import spent

__all__ = ["Keeper", "to_block", "to_message", "expand", "repaired", "closing_messages", "closing_marker", "close_open", "has_blocks",
           "NOT_RUN", "VERSION"]

log = logging.getLogger(__name__)

#: The block shape. A reader of a higher number reads nothing of it (`expand` skips it), so an older binary
#: never draws a part it cannot place. 2 added `origin` to a user block.
VERSION = 2

#: The `origin` keys a block keeps and reads back: the receipt and what it covers (`provenance.STORED_KEYS`),
#: and `spans`. SECURITY: never a verdict; an agent can write any key, so no reader trusts one not named here.
_ORIGIN_KEYS = provenance.STORED_KEYS
_SPAN_KEYS = (*provenance.STORED_KEYS, "text")


def stored_origin(origin: dict) -> dict:
    """`origin` as a block keeps it, and as a replay reads it back: only the allowed keys, and for a message made of steered ones only the allowed keys of each."""
    kept = {k: origin[k] for k in _ORIGIN_KEYS if k in origin}
    if isinstance(origin.get("spans"), list):
        kept["spans"] = [{k: p[k] for k in _SPAN_KEYS if k in p} for p in origin["spans"] if isinstance(p, dict)]
    return kept

#: What a call that never ran is told, when nothing says why: a replay of a run that was killed before it answered.
NOT_RUN = "Not run: the run ended before this step."

#: The part types a provider's reasoning is stored as, in the order the model produced it. Carried on the loop's message under `reasoning`.
_REASONING = ("thinking", "redacted_thinking", "reasoning")


def closing_marker(status: str, said: str = "") -> str:
    """The assistant words that close a turn which ended without an answer, so the next turn does not answer its question now. One text for the transcript
    (the loop writes it as the run ends) and for a thread row with no blocks (`compacthistory`)."""
    if status == "cancelled":
        return ("[The user stopped this turn before it finished. Its question is closed: do not answer it now, unless the newest message asks for it "
                "again. Answer the newest user message.]")
    # NO BRACKETS in the quoted text, so a failure line cannot close the marker's own.
    quoted = " ".join(str(said or "").split()).replace("[", "(").replace("]", ")")[:160]
    return (f"[This turn failed ({status}{': ' + quoted if quoted else ''}). The question above it was never answered and is closed: do not answer it now, "
            f"unless the newest message asks for it again. Answer the newest user message.]")


# ------------------------------------------------------------------------------------------ the two-way translation


def to_block(message: dict, by: dict | None = None) -> dict:
    """One loop message as a neutral block. `by` is `{provider, model}` for an assistant message: who produced it."""
    role = message.get("role")
    text = str(message.get("content") or "")
    if role == "tool":
        part = {"type": "tool_result", "call_id": message.get("tool_call_id"), "name": message.get("name"), "text": text}
        if message.get("ref"):
            part["ref"] = str(message["ref"])                       # the run that made the result, which a stub names (`core.compaction.domain.inline.ref_of`)
        return {"v": VERSION, "role": "tool", "parts": [part]}
    parts: list[dict] = [dict(part) for part in message.get("reasoning") or []]
    if text:
        parts.append({"type": "text", "text": text})
    parts.extend({"type": "tool_use", "id": c["id"], "name": c["function"]["name"], "input": _parsed(c["function"].get("arguments"))}
                 for c in message.get("tool_calls") or [])
    block: dict = {"v": VERSION, "role": role, "parts": parts}
    if by and role == "assistant":
        block["by"] = {"provider": str(by.get("provider") or ""), "model": str(by.get("model") or "")}
    if role == "user" and isinstance(message.get("origin"), dict):
        block["origin"] = stored_origin(message["origin"])
    if role == "user" and (images := [i for i in message.get("images") or () if type(i) is int]):
        block["images"] = images                                    # ids only (`core.sessions.images`): the bytes stay in their own table
    return block


def to_message(block: dict) -> dict:
    """The loop's own message for a block: the inverse of `to_block`. A reasoning part rides on the message under `reasoning` with the `produced_by` stamp,
    which an adapter reads to hand the part back to the model that produced it and to no other."""
    parts = block.get("parts") or []
    if block["role"] == "tool":
        result = next((p for p in parts if p.get("type") == "tool_result"), {})
        message: dict = {"role": "tool", "tool_call_id": result.get("call_id"), "name": result.get("name"), "content": result.get("text", "")}
        if result.get("ref"):
            message["ref"] = result["ref"]
        return message
    message: dict = {"role": block["role"], "content": "".join(p.get("text", "") for p in parts if p.get("type") == "text")}
    calls = [p for p in parts if p.get("type") == "tool_use"]
    if calls:
        message["tool_calls"] = [
            {"id": c["id"], "type": "function",
             "function": {"name": c["name"],
                          # a JSON STRING on the wire (Ollama's decoder rejects an object here), as `_assistant_message` writes it
                          "arguments": json.dumps(c["input"]) if isinstance(c["input"], dict) else c["input"]}}
            for c in calls]
    reasoning = [p for p in parts if p.get("type") in _REASONING]
    if reasoning:
        message["reasoning"] = reasoning
        if block.get("by"):
            message["produced_by"] = block["by"]
    if block["role"] == "user" and isinstance(block.get("origin"), dict):
        message["origin"] = {**stored_origin(block["origin"]), "role": "user"}
    if block["role"] == "user" and (images := [i for i in block.get("images") or () if type(i) is int]):
        message["images"] = images
    return message


def _parsed(arguments):
    if isinstance(arguments, str):
        try:
            return json.loads(arguments)
        except ValueError:
            return arguments
    return arguments


# ------------------------------------------------------------------------------------------------- writing


class Keeper:
    """Files one run's messages in its conversation's transcript. `add` never raises: the transcript is a copy for the next turn and the run is the work, so a
    block the database will not take is logged and the run goes on."""

    def __init__(self, conn: sqlite3.Connection, session_id: str, trace_id: str, anchor_id: int) -> None:
        self.conn, self.session_id, self.trace_id, self.anchor_id = conn, session_id, trace_id, anchor_id
        #: How many blocks could not be written (and were logged): a transcript that is missing some is still valid to replay, and this is how a test or a report says so.
        self.lost = 0

    @classmethod
    def for_run(cls, conn: sqlite3.Connection, trace_id: str) -> "Keeper | None":
        """The keeper for a run that answers a question in a conversation, read from its own row so a resumed leg keeps adding to the same transcript. None for
        a job, a probe or a background task, which have no thread to be replayed into."""
        row = conn.execute(
            "SELECT conversation_id, anchor_message_id, parent_trace_id, source FROM runs WHERE trace_id = ?",
            (trace_id,)).fetchone()
        if (row is None or not row["conversation_id"] or row["anchor_message_id"] is None
                or row["parent_trace_id"] or row["source"] in ("subagent", "compact")):
            return None
        return cls(conn, row["conversation_id"], trace_id, int(row["anchor_message_id"]))

    def add(self, message: dict, by: dict | None = None) -> None:
        self._write([to_block(message, by)], "message")

    def snapshot(self, messages: list[dict]) -> None:
        """The conversation as a compaction left it (everything but the system prompt), written as one group: a replay starts from the newest. The group's
        `epoch` is the sequence number of its first block."""
        blocks = [to_block(m, (m.get("produced_by") if isinstance(m.get("produced_by"), dict) else None)) for m in messages if m.get("role") != "system"]
        self._write(blocks, "snapshot")

    def _write(self, blocks: list[dict], kind: str) -> None:
        """One group of blocks at the next sequence numbers, read inside the write transaction
        (`BEGIN IMMEDIATE`); a key clash is retried once. A block that still fails is logged and counted in
        `lost`, never raised: the transcript is a copy, and a replay is valid for any subset (`repaired`)."""
        if not blocks:
            return
        rows = [json.dumps(block, ensure_ascii=False) for block in blocks]
        for attempt in (1, 2):
            try:
                self._insert(rows, kind)
                return
            except sqlite3.IntegrityError as exc:
                failure = exc                                       # a clash on the sequence: read it again, once
            except sqlite3.Error as exc:
                failure = exc
                break
        self.lost += len(rows)
        log.error("transcript: %d block(s) of %s were NOT kept (%s: %s); the next replay is valid without them", len(rows), self.trace_id,
                  type(failure).__name__, failure)

    def _insert(self, rows: list[str], kind: str) -> None:
        own = not self.conn.in_transaction
        try:
            if own:
                self.conn.execute("BEGIN IMMEDIATE")
            first = int(self.conn.execute("SELECT COALESCE(MAX(seq), -1) + 1 FROM run_blocks WHERE session_id = ?", (self.session_id,)).fetchone()[0])
            self.conn.executemany(
                "INSERT INTO run_blocks (session_id, seq, trace_id, anchor_id, kind, epoch, block) VALUES (?, ?, ?, ?, ?, ?, ?)",
                [(self.session_id, first + at, self.trace_id, self.anchor_id, kind, first if kind == "snapshot" else None, row)
                 for at, row in enumerate(rows)])
            if own:
                self.conn.commit()
        except BaseException:
            if own and self.conn.in_transaction:
                self.conn.rollback()
            raise


# --------------------------------------------------------------------------------------- closing calls


def _call_ids(message: dict) -> list[tuple[str, str]]:
    return [(c["id"], c["function"]["name"]) for c in message.get("tool_calls") or []]


def _result(call_id: str, name: str, why: str) -> dict:
    return {"role": "tool", "tool_call_id": call_id, "name": name, "content": why}


def closing_messages(messages: list[dict], why: str, keep: tuple[str, ...] = ()) -> list[dict]:
    """A `Not run` result for each unanswered call of the run's last reply, except `keep` (the call on the
    owner's card, which its resume answers), so any ending leaves a transcript the next request accepts."""
    last = max((i for i, m in enumerate(messages) if m.get("tool_calls")), default=None)
    if last is None:
        return []
    answered = {m.get("tool_call_id") for m in messages[last + 1:] if m.get("role") == "tool"}
    return [_result(i, n, why) for i, n in _call_ids(messages[last]) if i not in answered and i not in keep]


def close_open(conn: sqlite3.Connection, trace_id: str, why: str) -> int:
    """Answer every unanswered call of a run's last reply with `why`, in the caller's transaction; how many.
    For a pause closed outside the loop (`approval_decide.close_paused_run`): no resume will answer it, and a
    replay's `NOT_RUN` reads as a failed command. Never raises, like `Keeper.add`."""
    try:
        keeper = Keeper.for_run(conn, trace_id)
        if keeper is None:
            return 0
        rows = conn.execute("SELECT block FROM run_blocks WHERE trace_id = ? AND kind = 'message' ORDER BY seq", (trace_id,)).fetchall()
    except sqlite3.Error as exc:
        log.error("transcript: the calls run %s left open were not answered (%s: %s); the next replay closes them", trace_id, type(exc).__name__, exc)
        return 0
    messages = []
    for row in rows:
        try:
            block = json.loads(row[0])
            if int(block.get("v", 0)) <= VERSION:
                messages.append(to_message(block))
        except (ValueError, TypeError, KeyError, AttributeError):
            continue                                        # a row `_run` leaves out of the replay too
    owed = closing_messages(messages, why)
    for message in owed:
        keeper.add(message)
    return len(owed)


def repaired(messages: list[dict], why: str = NOT_RUN) -> list[dict]:
    """`messages` made valid for any subset of what was written: a result added for each call with none (after
    its reply's other results), and a result with no call dropped: the Messages API refuses either."""
    out: list[dict] = []
    at = 0
    while at < len(messages):
        message = messages[at]
        at += 1
        if message.get("role") == "tool":
            continue                                        # no call of its own in front of it: an orphan
        out.append(message)
        if not message.get("tool_calls"):
            continue
        asked = {i for i, _ in _call_ids(message)}
        results: list[dict] = []
        while at < len(messages) and messages[at].get("role") == "tool":
            if messages[at].get("tool_call_id") in asked:
                results.append(messages[at])
            at += 1
        answered = {m.get("tool_call_id") for m in results}
        out.extend(results)
        out.extend(_result(i, n, why) for i, n in _call_ids(message) if i not in answered)
    return out


# --------------------------------------------------------------------------------------------- the replay


def has_blocks(conn: sqlite3.Connection, session_id: str) -> bool:
    return conn.execute("SELECT 1 FROM run_blocks WHERE session_id = ? LIMIT 1", (session_id,)).fetchone() is not None


def expand(conn: sqlite3.Connection, session_id: str, entries: tuple[tuple[dict, int | None], ...],
           starting: str | None = None) -> tuple[tuple[dict, int | None], ...]:
    """`entries` (`sessions.history_for_compaction`'s) with each question that has a run in the transcript
    replaced by that run's blocks, in written order. That run's rows are left out; a row with no run stays.

    Starts from the newest snapshot on the branch: entries before its question are dropped. `starting` is the
    run being started, whose adopted steers (`adopt_steers`) its question already holds."""
    ids = [row_id for _, row_id in entries if row_id is not None]
    if not ids:
        return entries
    marks = ",".join("?" * len(ids))
    if starting:
        mine = {int(r["id"]) for r in conn.execute(f"SELECT id FROM messages WHERE id IN ({marks}) AND trace_id = ?", [*ids, starting])}
        entries = tuple(e for e in entries if e[1] not in mine)
    stored = conn.execute(
        f"SELECT seq, trace_id, anchor_id, kind, epoch, block FROM run_blocks WHERE session_id = ? AND anchor_id IN ({marks}) ORDER BY seq",
        [session_id, *ids]).fetchall()
    # A snapshot with no epoch is a row no replay can place; it is left out, as a block `_run` cannot read is, so that one bad row does not fail every later turn.
    for row in [r for r in stored if r["kind"] == "snapshot" and r["epoch"] is None]:
        log.warning("transcript row %s of run %s is a snapshot with no epoch and is left out of the replay", row["seq"], row["trace_id"])
    stored = [r for r in stored if r["kind"] != "snapshot" or r["epoch"] is not None]
    if not stored:
        return entries
    by_anchor: dict[int, list] = {}
    for row in stored:
        by_anchor.setdefault(int(row["anchor_id"]), []).append(row)
    runs = {row["trace_id"] for row in stored}
    traces = {int(r["id"]): r["trace_id"] for r in conn.execute(f"SELECT id, trace_id FROM messages WHERE id IN ({marks})", ids)}

    epoch = max((int(r["epoch"]) for r in stored if r["kind"] == "snapshot"), default=None)
    snapped_in = next((int(r["anchor_id"]) for r in stored if r["kind"] == "snapshot" and int(r["epoch"]) == epoch), None)
    last_snap = max((int(r["seq"]) for r in stored if r["kind"] == "snapshot" and int(r["epoch"]) == epoch), default=-1)

    out: list[tuple[dict, int | None]] = []
    live = epoch is None                        # false until the question the newest snapshot was taken in
    for message, row_id in entries:
        if row_id in by_anchor:
            if epoch is not None and row_id == snapped_in:
                live = True
                out.extend(_run(conn, by_anchor[row_id], row_id, after=last_snap, epoch=epoch))
            elif live:
                out.extend(_run(conn, by_anchor[row_id], row_id, after=-1, epoch=None))
        elif traces.get(row_id) in runs:
            continue
        elif live:
            out.append((message, row_id))
    return tuple(out)


def _anchor_origin(conn: sqlite3.Connection, anchor_id: int, words: str) -> dict | None:
    """The receipt of the question's own row, for a user block (written before block version 2: the caller's gate) that names none and holds exactly that row's words, or None. Only the keys of a receipt are read back (`provenance.parse`); whether it
    vouches for these words in this place is the sentinel's to say when the turn presents the block, so a row with a receipt that does not fit changes nothing."""
    row = conn.execute("SELECT role, content, origin FROM messages WHERE id = ?", (anchor_id,)).fetchone()
    return provenance.parse(row["origin"]) if row is not None and row["role"] == "user" and (row["content"] or "") == words else None


def _placed(origin: dict, trace: str, anchor_id: int) -> dict:
    """`origin` for a message block, at the block's own place: the run that wrote it and the row it answers (a
    summary receipt is minted at `SUMMARY_SEQ`). SECURITY: the stored place never wins
    (`thread._with_origins`), since an agent can write a block. A snapshot is the exception: its rows keep the
    places their receipts name."""
    return {**origin, "trace": trace, "seq": provenance.SUMMARY_SEQ if origin.get("kind") == provenance.SYSTEM else anchor_id}


def _run(conn: sqlite3.Connection, rows: list, anchor_id: int, *, after: int, epoch: int | None) -> list[tuple[dict, int | None]]:
    """One question's blocks as loop messages, tagged with its row. With an `epoch`: that snapshot's blocks first, then only what came after it."""
    wanted = [r for r in rows if (r["kind"] == "snapshot" and epoch is not None and int(r["epoch"]) == epoch)
              or (r["kind"] == "message" and int(r["seq"]) > after)]
    messages = []
    sentinel = provenance.enforced()
    for row in wanted:
        # A row that does not parse is left out and logged, not raised (it would fail every later turn);
        # `repaired` closes what it leaves open.
        try:
            block = json.loads(row["block"])
            if int(block.get("v", 0)) <= VERSION:
                message = to_message(block)
                if isinstance(message.get("origin"), dict):
                    message["origin"] = (_placed(message["origin"], row["trace_id"], anchor_id) if row["kind"] == "message"
                                         else {"trace": row["trace_id"], "seq": anchor_id, **message["origin"]})
                elif message["role"] == "user" and sentinel:
                    # SECURITY: no key is no receipt. The one exception is a pre-v2 block that is the
                    # question's row: it takes that row's receipt, which the sentinel checks against the
                    # words.
                    anchored = _anchor_origin(conn, anchor_id, message["content"]) if int(block.get("v", 0)) < 2 else None
                    message["origin"] = {"trace": row["trace_id"], **(anchored or provenance.NO_ORIGIN), "seq": anchor_id, "role": "user"}       # the row's own receipt: minted where it names, and for this row
                messages.append(message)
        except (ValueError, TypeError, KeyError, AttributeError) as exc:
            log.warning("transcript row %s of run %s is not readable and is left out of the replay: %s: %s", row["seq"], row["trace_id"], type(exc).__name__, exc)
    # WHAT A LATER TURN CANNOT USE IS LEFT OUT (`spent`): a steered answer's first draft its continuation wrote again.
    return [(m, anchor_id) for m in repaired(spent.trimmed(messages))]
