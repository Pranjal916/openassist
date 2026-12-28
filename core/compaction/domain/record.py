"""What one pass did, as the trace and the receipt read it: an open JSON object stored in `compaction_records`, so a field can be added with no migration."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Literal

__all__ = ["Rung", "Outcome", "Caller", "CompactionRecord", "RECEIPT_KEYS", "receipt_facts"]

Rung = Literal["clear", "summary"]
#: `cleared` (rung 1 paid, or stood in for a checkpoint that was thrown away), `summarised`, `fallback` (the summariser failed and the checkpoint was written with no model), `ineffective` (a summary pass whose measured prompt
#: stayed above 85% of the trigger; set by the loop once the provider has counted). A record with outcome `held` is no pass but a wait (`adapters/loop.keep_hold`): a summary that came back no
#: smaller, filed on the conversation so the next turn does not ask again until the prompt has grown. It is never a `CompactionRecord`, rides no call and counts as no rebuild.
Outcome = Literal["cleared", "summarised", "fallback", "ineffective"]
#: `auto` (the trigger), `overflow` (the provider said "too long" or the request would not fit), `manual` (`/compact`), `background` (the pass after an answer,
#: `adapters/background.py`: an automatic pass from `numbers.EARLY_PERCENT` of the trigger).
Caller = Literal["auto", "overflow", "manual", "background"]


@dataclass(frozen=True)
class CompactionRecord:
    """Tokens are estimates (`units.estimate_tokens`) except `measured_after`, the provider's own count of the next call."""

    rung: Rung
    outcome: Outcome
    caller: Caller
    trigger: int
    window: int
    #: "measured" (the provider's count plus what was appended) or "estimate".
    basis: str
    before: int
    after: int
    freed: int
    tail_tokens: int = 0
    kept_owner_rows: int = 0
    #: Messages the checkpoint replaced.
    folded: int = 0
    #: How far the request was shortened to fit the summariser's window (0 none, 1 cut, 2 stubs, 3 oldest units dropped).
    levels: int = 0
    #: Why the pass is not the one asked for, or "": the summariser failed and the checkpoint was written with no model, or its checkpoint was thrown away (past its cap, or
    #: repeating) and rung 1 stood in.
    fallback: str = ""
    #: A clear that stood in for a thrown-away checkpoint leaves the wait a summary that came back no smaller does: the prompt size an automatic pass waits for. 0 for no wait.
    hold: int = 0
    #: Why the summary call's checkpoint was thrown away (`length` or `repeating`), or "": a pass that was cut counts, with the `ineffective` ones, toward the two that stop the automatic passes.
    cut: str = ""
    #: The summary call's model, tokens, units, latency and cached share; None when no model was asked.
    summariser: dict[str, Any] | None = None
    summary_cache_read: int = 0
    measured_after: int | None = None
    #: The system prompt, skills and the model line were read again (a summary pass only).
    prefix_reread: bool = False
    #: The checkpoint message's words (a summary pass only): the divider the thread draws for the pass is made from them.
    summary: str = ""
    extra: dict[str, Any] = field(default_factory=dict)

    def line(self) -> str:
        """The one log line."""
        return (f"compaction {self.outcome} ({self.rung}, {self.caller}, {self.basis}): {self.before:,} -> {self.after:,} tokens, trigger {self.trigger:,}, "
                f"freed {self.freed:,}, tail {self.tail_tokens:,}, owner rows {self.kept_owner_rows}, folded {self.folded}"
                + (f", fallback: {self.fallback}" if self.fallback else ""))


#: What a receipt reads of a pass, and so what rides the live span and a reloaded turn's line: never `summary` (the checkpoint's own words, kept once, on the divider) or `summariser`.
RECEIPT_KEYS = ("rung", "outcome", "caller", "trigger", "window", "basis", "before", "after", "freed", "measured_after", "fallback")


def receipt_facts(record: dict[str, Any]) -> dict[str, Any]:
    """The facts of `record` (a stored or live record, as JSON) a receipt reads, those it has."""
    return {key: record[key] for key in RECEIPT_KEYS if key in record}
