"""What the loop plugs the engine into: the owner's keys, the summariser the owner chose (else the run's model), the judging of a pass by the provider's own count, and the
prefix read again at a summary pass."""

from __future__ import annotations

import dataclasses
import json
import logging
import sqlite3
from collections.abc import Callable
from typing import Any

from core.compaction.domain import numbers, units
from core.compaction.domain.record import CompactionRecord
from core.config import routing as dial_mod
from core.db.tool_input import redacted_tool_output
from core.security import rails
from core.types import new_id

__all__ = ["Policy", "policy", "redact", "chosen", "judged", "Reread", "HELD", "keep_hold", "keep_pass", "stopped", "held_at", "last_measured", "size_read"]

log = logging.getLogger(__name__)


@dataclasses.dataclass(frozen=True)
class Policy:
    """The owner's five keys (`config/policy.json`, the `agent` block): the trigger's share of the room, the most a prompt may carry before a pass, how long the summary waits,
    how far past the size it is asked for the checkpoint may write, and how long a message sent while the pass after an answer runs is held for it (`adapters/background.py`)."""

    percent: int
    max_prompt: int
    seconds: float
    cap_percent: int = numbers.SUMMARY_CAP_PERCENT
    wait_seconds: float = numbers.WAIT_SECONDS


def policy() -> Policy:
    """Read at each pass, so an edit applies without a restart."""
    return Policy(percent=rails.agent_optional_positive_int("compaction_window_percent") or numbers.TRIGGER_PERCENT,
                  max_prompt=rails.agent_optional_positive_int("compaction_max_prompt_tokens") or numbers.MAX_PROMPT,
                  seconds=float(rails.agent_optional_positive_int("max_compaction_summary_seconds") or numbers.SUMMARY_SECONDS),
                  cap_percent=rails.agent_optional_positive_int("compaction_summary_cap_percent") or numbers.SUMMARY_CAP_PERCENT,
                  wait_seconds=float(rails.agent_optional_positive_int("max_compaction_wait_seconds") or numbers.WAIT_SECONDS))


#: The text as the trace record keeps it (a secret taken out), for the anchor index.
redact = redacted_tool_output


def chosen(client: Any, model: str, *, budget: float | None = None) -> tuple[Any, str]:
    """`(client, model)` that writes the checkpoint: the owner's `summariser` role when it is set and can be built, else the model the run is on. A role, never "local" or
    "cloud": the same rule for the loop and for `/compact`. The budget goes with the client (`core.settings.budget.budget_remaining`): `admission` refuses a metered pick
    without one, which would leave the role naming a model that never runs."""
    picked = dial_mod.current().summariser()
    if picked is None or picked[1] == model:
        return client, model
    try:
        from core.inference import model as model_mod
        return model_mod.client_for(provider=picked[0], model=picked[1], budget_remaining_usd=budget), picked[1]
    except Exception as exc:                                                   # noqa: BLE001 -- an unreachable role falls back to the run's model, said once
        log.warning("the summariser %s/%s is not available (%s); the run's own model writes the checkpoint", picked[0], picked[1], type(exc).__name__)
        return client, model


def judged(record: CompactionRecord, prompt: int) -> CompactionRecord:
    """`record` with what the provider counted for the call after the pass. A summary pass that left the prompt above 85% of its trigger is `ineffective`."""
    outcome = "ineffective" if record.rung == "summary" and prompt > int(record.trigger * numbers.INEFFECTIVE_SHARE) else record.outcome
    return dataclasses.replace(record, measured_after=prompt, outcome=outcome)  # type: ignore[arg-type]


class Reread:
    """`Prefix` over a function of the system message: any failure leaves the system message as it was."""

    def __init__(self, fn: Callable[[dict[str, Any]], dict[str, Any]]) -> None:
        self._fn = fn

    def reread(self, system: dict[str, Any]) -> dict[str, Any]:
        try:
            return self._fn(system)
        except Exception:                                                      # noqa: BLE001
            log.warning("the system message could not be read again at a summary pass; it carries on as it was", exc_info=True)
            return system


#: The outcome of a record that is only a wait: a summary call that came back no smaller changed nothing, and the next turn must not ask for it again until the prompt has grown.
HELD = "held"


def keep_hold(conn: sqlite3.Connection | None, trace_id: str, *, hold: int, caller: str, cut: str = "") -> None:
    """File the wait of a pass that came back no smaller on the run's conversation: a `compaction_records` row of its own (outcome `held`, the prompt size the next automatic pass waits for). It rides
    no model call, so no receipt counts a rebuild that did not happen. `cut` is why the checkpoint was thrown away, when it was (`engine.Result.cut`): such a wait counts toward the two passes that stop the
    automatic ones (`counts_as_ineffective`), and one that only came back no smaller does not. Never raises: the wait is an optimisation, and a store that will not take it leaves the run to ask once more."""
    if conn is None or hold <= 0:
        return
    try:
        conn.execute("INSERT INTO compaction_records (span_id, trace_id, record) VALUES (?, ?, ?)",
                     (new_id(), trace_id, json.dumps({"rung": "summary", "outcome": HELD, "caller": caller, "hold": hold, **({"cut": cut} if cut else {})}, separators=(",", ":"))))
        if not conn.in_transaction:
            conn.commit()
    except sqlite3.Error:
        log.warning("the wait after a summary that came back no smaller could not be filed; the next turn may ask once more", exc_info=True)


def keep_pass(conn: sqlite3.Connection | None, trace_id: str, record: CompactionRecord) -> None:
    """File a pass that rode no call of the run `trace_id` on that run's conversation, as `keep_hold` files a wait: the pass after an answer (`adapters/background.py`) is
    a run of its own that names no conversation, so this is what `held_at` and `stopped` read of it. Without the checkpoint's words (the divider holds them), so `thread.divide`
    never draws it a second time. Never raises, for `keep_hold`'s reason."""
    if conn is None:
        return
    try:
        conn.execute("INSERT INTO compaction_records (span_id, trace_id, record) VALUES (?, ?, ?)",
                     (new_id(), trace_id, json.dumps({k: v for k, v in dataclasses.asdict(record).items() if k != "summary"}, separators=(",", ":"))))
        if not conn.in_transaction:
            conn.commit()
    except sqlite3.Error:
        log.warning("the pass after run %s could not be filed on its conversation; the next turn may ask once more", trace_id, exc_info=True)


def stopped(conn: sqlite3.Connection | None, conversation: str, *, excluding: str = "") -> tuple[bool, int]:
    """`(stopped, cut)`: whether the conversation's last two passes both did not help, which stops the automatic ones, and how many of those two were checkpoints thrown away
    (the window guard says the stop as what it was). `excluding` is a run whose own passes are its to count. A store that cannot be read stops nothing."""
    if conn is None or not conversation:
        return False, 0
    try:
        rows = conn.execute(
            "SELECT c.record FROM compaction_records c JOIN runs r ON r.trace_id = c.trace_id WHERE r.conversation_id = ? AND r.trace_id != ? ORDER BY c.rowid DESC LIMIT 20",
            (conversation, excluding)).fetchall()
        # A WAIT IS NOT A PASS: a `held` record (a summary that changed nothing) is neither of the two that stop the automatic ones, and does not stand between them, unless it says its
        # checkpoint was thrown away (`cut`): that is a pass that did not help, as is a clear that stood in for one.
        records = [json.loads(r[0]) for r in rows]
        passes = [(stands, bool(record.get("cut"))) for record in records if (stands := counts_as_ineffective(record)) is not None][:numbers.INEFFECTIVE_PASSES]
    except (sqlite3.Error, ValueError, AttributeError):
        return False, 0
    if len(passes) == numbers.INEFFECTIVE_PASSES and all(stands for stands, _ in passes):
        return True, sum(cut for _, cut in passes)
    return False, 0


def counts_as_ineffective(record: dict[str, Any]) -> bool | None:
    """How a filed record stands toward the two passes that stop the automatic ones: True for a summary pass that did not help (`ineffective`) or a checkpoint that was thrown away (`cut`, on a
    clear that stood in for it or on its wait), False for any other pass, None for a plain wait, which is no pass and sits between two without breaking or making the count."""
    if record.get("cut") or record.get("outcome") == "ineffective":
        return True
    return None if record.get("outcome") == HELD else False


def held_at(conn: sqlite3.Connection | None, conversation: str) -> int:
    """The prompt size an automatic pass of this conversation waits for: the newest record of the conversation says so when it carries a `hold` (a `held` one, or a clear that stood in
    for a checkpoint that was thrown away), and a pass that rewrote the conversation since ends the wait. 0 for no wait, and for a conversation nobody can name."""
    if conn is None or not conversation:
        return 0
    try:
        row = conn.execute("SELECT c.record FROM compaction_records c JOIN runs r ON r.trace_id = c.trace_id WHERE r.conversation_id = ? ORDER BY c.rowid DESC LIMIT 1", (conversation,)).fetchone()
        record = json.loads(row[0]) if row is not None else None
    except (sqlite3.Error, ValueError, TypeError):
        return 0
    held = record.get("hold") if isinstance(record, dict) else 0
    return held if isinstance(held, int) and not isinstance(held, bool) and held > 0 else 0


#: The model calls of the conversation's last runs, newest first: what the provider counted (fresh plus cached input), the breakdown the loop filed on the call, when, whether a pass was filed
#: against the call (it made room for that call), and the model the run was asked for. Foreground runs, for a foreground asker: a subagent shares its parent's conversation id and sends other messages.
_CALLS = (
    "SELECT COALESCE(e.tokens_in, 0) + COALESCE(e.cache_read, 0), e.timings, e.ts, c.span_id IS NOT NULL, r.model "
    "FROM runs r JOIN events e ON e.trace_id = r.trace_id LEFT JOIN compaction_records c ON c.span_id = e.span_id "
    "WHERE r.trace_id IN (SELECT trace_id FROM runs WHERE conversation_id = :conversation AND parent_trace_id IS NULL ORDER BY started_ts DESC LIMIT 12) AND e.kind = 'model_call' "
    "AND NOT EXISTS (SELECT 1 FROM runs a WHERE a.trace_id = :this AND a.parent_trace_id IS NOT NULL) ORDER BY e.id DESC LIMIT 60")


def _estimate_of(timings: Any) -> int:
    """The loop's own estimate of the prompt a call sent, from the breakdown it filed on the call (`timings.context_tokens`: persona, memory, system, history, results and schemas, which add up to
    the messages and the offered tools' schemas at the estimator's rate). 0 for a row that is not that."""
    try:
        parts = json.loads(timings)["context_tokens"].values()
    except (ValueError, TypeError, KeyError, AttributeError):
        return 0
    return sum(parts) if parts and all(isinstance(p, int) and not isinstance(p, bool) and p >= 0 for p in parts) else 0


def size_read(counted: int, timings: Any) -> int | None:
    """The size the trigger read for a stored call that did not file its own (`timings.context_size`, `core/agent/turn.py`): the provider's `counted` against the breakdown the call filed,
    read as `last_measured` reads it (`units.carried`). None when either is missing."""
    carried = units.carried(counted, _estimate_of(timings)) if counted > 0 else None
    return carried.prompt if carried is not None else None


def last_measured(conn: sqlite3.Connection | None, conversation: str, trace_id: str, model: str) -> units.Measured | None:
    """The provider's count of the conversation's last call that reported one, as a carried count (`units.carried`) for the first check of a new turn; None when there is none to trust.

    NEWEST FIRST, a call that reported no usage is passed over for the one before it, since no pass came between: a pass is told by the record filed on the call after it, so a call with no count
    that carries one ends the walk, and one that has a count measured the rewritten conversation. A count is not carried across a run asked for another model (`runs.model`: another tokeniser), for a
    subagent's run or asker, or past a manual `/compact` (a divider with no run, newer than the call): the conversation was rewritten and the count describes another. A conversation that grew back
    past what it was is not told apart from one that did not, which is why `prompt_size` reads a shorter one as rewritten."""
    if conn is None or not conversation or not model:
        return None
    try:
        for counted, timings, ts, passed, ran_on in conn.execute(_CALLS, {"conversation": conversation, "this": trace_id}).fetchall():
            if ran_on != model:
                return None
            estimate = _estimate_of(timings)
            if counted > 0 and estimate > 0:
                rewritten = conn.execute("SELECT 1 FROM messages WHERE session_id = ? AND kind = 'compaction' AND trace_id IS NULL AND created_ms > ? LIMIT 1", (conversation, ts)).fetchone()
                return None if rewritten is not None else units.carried(int(counted), estimate)
            if passed:
                return None
    except sqlite3.Error:
        log.warning("the conversation's last call could not be read for the first check of the turn; it reads the estimate", exc_info=True)
    return None
