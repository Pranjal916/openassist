"""The one entry point. `run` keeps a conversation inside the window in at most one pass: rung 1 clears old tool output, rung 2 asks the summariser for a checkpoint.
Below the trigger the pass before a model call still clears what is older than the newest questions once that pays (`numbers.STALE_TURNS`), and the web results the model has
answered from (`clear.read_pages`), so a long chat stops replaying old output.

The caller supplies the messages and the numbers it knows (the window, the reserve, what the provider measured); the engine returns the messages to carry on with and a record, or
the messages unchanged. It writes nothing: the loop files the snapshot, the record and the memory of the pass.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from typing import Any

from core.compaction.domain import anchors, checkpoint, clear, contacts, numbers, pronouns, refs, runaway, tasks, units
from core.compaction.domain.record import Caller, CompactionRecord
from core.compaction.domain.units import Msg
from core.compaction.ports import Prefix, Reply, Summariser, SummaryLateError
from core.types import CONTEXT_CALL

__all__ = ["Request", "Result", "fold_tokens", "kept_tail", "run", "starts_at"]



def _same(text: str) -> str:
    return text


@dataclass(frozen=True)
class Request:
    """What one pass is asked. `caller` is "auto" (the trigger), "background" (the pass after an answer: automatic, from `numbers.EARLY_PERCENT` of the trigger), "overflow"
    (the provider said too long: runs whatever the size) or "manual" (`/compact`: rung 2, with `instructions` as the focus of the checkpoint). `stopped` is True once two
    summary passes in a row left the prompt above the ineffective line: automatic passes then stop."""

    messages: Sequence[Msg]
    window: int | None
    reserve: int
    held: int = 0
    measured: units.Measured | None = None
    caller: Caller = "auto"
    instructions: str = ""
    stopped: bool = False
    #: An automatic pass waits until the prompt reaches this: a pass whose summary call came back no smaller said so with `Result.hold`.
    hold: int = 0
    percent: int = numbers.TRIGGER_PERCENT
    max_prompt: int = numbers.MAX_PROMPT
    #: The most the checkpoint may write, as a share of the size it is asked for (`numbers.summary_cap`).
    cap_percent: int = numbers.SUMMARY_CAP_PERCENT
    #: Passed over every text the anchor index reads, so a secret cannot enter it.
    redact: Callable[[str], str] = _same


@dataclass(frozen=True)
class Result:
    messages: list[Msg]
    record: CompactionRecord | None = None
    #: Why a pass that was asked for did nothing: "nothing to compact" or "not smaller".
    reason: str = ""
    #: Where the kept tail began in the messages that were passed in (the divider names the row before it); 0 when nothing was folded.
    tail: int = 0
    #: What the summary calls cost whatever came of them (`calls`, `units`, ...), so a pass that came back no smaller is still charged to the run.
    spent: dict[str, Any] = field(default_factory=dict)
    #: A summary call that came back no smaller would come back the same until the history grows: the prompt size an automatic pass should wait for (the size now plus the rung-1 payoff), else 0.
    #: A pass that asked nobody (nothing to fold) costs nothing to repeat and sets none.
    hold: int = 0
    #: Why the summary call's checkpoint was thrown away (`runaway.LENGTH` or `runaway.REPEATING`), or "": a pass that was cut counts toward the two that stop the automatic ones.
    cut: str = ""


def starts_at(sizes: numbers.Sizes, caller: Caller) -> int:
    """The prompt size an automatic pass waits to pass: the trigger, or for the pass after an answer `numbers.EARLY_PERCENT` of it."""
    return sizes.trigger * numbers.EARLY_PERCENT // 100 if caller == "background" else sizes.trigger


def kept_tail(messages: list[Msg], budget: int, caller: Caller) -> int:
    """Where the kept tail begins (`units.tail_start`). When the whole chat fits in the tail, the owner's /compact keeps only the newest exchange, so it folds every
    older one; an automatic pass keeps its tail. What it folds may still be too little for a summary to be smaller (`fold_tokens`)."""
    tail = units.tail_start(messages, budget)
    first = 1 if messages and units.is_system(messages[0]) else 0
    return units.turns_tail(messages, 1) if caller == "manual" and tail <= first else tail


def fold_tokens(messages: list[Msg], tail: int, owner_budget: int) -> int:
    """The tokens a checkpoint would stand in for: every row before `tail` but the owner's rows that stay whole (`checkpoint.owner_rows`). At or under
    `numbers.summary_target` of it, no summary can be smaller."""
    first = 1 if messages and units.is_system(messages[0]) else 0
    owners = checkpoint.owner_rows(messages, tail, owner_budget, sentinel=checkpoint.signed(messages))
    return units.estimate_tokens(messages[first:tail]) - sum(units.estimate_tokens([messages[i]]) for i in owners)


def run(request: Request, summariser: Summariser, prefix: Prefix | None = None) -> Result:
    sizes = numbers.sizes(request.window, reserve=request.reserve, percent=request.percent, max_prompt=request.max_prompt)
    messages = list(request.messages)
    size, basis = units.prompt_size(messages, held=request.held, measured=request.measured)
    if request.caller == "auto" and size <= sizes.trigger:
        stale = clear.clear(messages, units.turns_tail(messages, numbers.STALE_TURNS))
        # ... AND WHAT THE WEB SENT BACK GOES ONCE IT WAS READ (`clear.read_pages`), whatever it frees: a page's answer rode every later call of a research chat.
        # One pass does both when the stale clear pays: a second rewrite in the same turn is a second prefix and a second cache write.
        pages = clear.read_pages(stale.messages if stale.freed >= numbers.STALE_PAYOFF else messages)
        cut = clear.Cleared(pages.messages, pages.freed + stale.freed, pages.count + stale.count) if stale.freed >= numbers.STALE_PAYOFF else pages
        if cut.count:
            return Result(cut.messages, CompactionRecord(rung="clear", outcome="cleared", caller=request.caller, trigger=sizes.trigger, window=sizes.window, basis=basis,
                                                         before=size, after=size - cut.freed, freed=cut.freed, folded=cut.count))
    if request.caller in ("auto", "background") and (size <= starts_at(sizes, request.caller) or request.stopped or size < request.hold):
        return Result(messages)
    tail = kept_tail(messages, sizes.tail, request.caller)
    common: dict[str, Any] = {"caller": request.caller, "trigger": sizes.trigger, "window": sizes.window, "basis": basis, "before": size,
                              "tail_tokens": units.estimate_tokens(messages[tail:])}

    cleared = clear.clear(messages, tail) if request.caller != "manual" else None
    if cleared is not None and cleared.freed >= sizes.payoff and size - cleared.freed <= sizes.trigger:
        return Result(cleared.messages, CompactionRecord(rung="clear", outcome="cleared", after=size - cleared.freed, freed=cleared.freed, folded=cleared.count, **common))

    first = 1 if messages and units.is_system(messages[0]) else 0
    if tail <= first:
        return Result(messages, reason="nothing to compact")
    return _summarise(request, summariser, prefix, sizes, messages, size, tail, first, common, cleared)


def _summarise(request: Request, summariser: Summariser, prefix: Prefix | None, sizes: numbers.Sizes, messages: list[Msg], size: int, tail: int, first: int,
               common: dict[str, Any], cleared: clear.Cleared | None) -> Result:
    sentinel = checkpoint.signed(messages)
    folded = messages[first:tail]
    owners = checkpoint.owner_rows(messages, tail, sizes.owner_rows, sentinel=sentinel)
    target = numbers.summary_target(units.estimate_tokens(folded), sizes.window)
    if fold_tokens(messages, tail, sizes.owner_rows) <= target:
        return Result(messages, reason="not smaller")      # what would be folded is no bigger than its checkpoint: no call can pay
    asked = checkpoint.instruction(target, earlier=any(checkpoint.is_summary(m) for m in folded), focus=request.instructions)
    # EVERYTHING THE REQUEST CARRIES, so the fit is decided here and never by a provider that truncates silently: the instruction, the tool schemas it is sent with, and the room the
    # wire reserves for the answer (the cap and the thinking allowance), which a local model spends inside its window.
    cap = numbers.summary_cap(target, request.cap_percent)
    extra = units.estimate_tokens([{"content": asked}]) + cap + summariser.thinking + request.held
    sent, levels = checkpoint.fit(messages, extra=extra, window=summariser.window or sizes.window)
    reply, spent, fallback = _ask(summariser, [*sent, {"role": "user", "content": asked}], target, cap)
    if reply is not None and reply.cut:
        return _cut_short(sizes, messages, size, cleared, reply.cut, spent, common)

    # WHAT THE CHECKPOINT KEEPS IS DERIVED TEXT: a phone number or an email address in it is masked (`contacts`), and the model's words never give the owner a gender (`pronouns`) nor
    # end in a reply to the newest message (`checkpoint.without_reply`).
    # The owner's own rows stay whole: a receipt binds their text.
    def scrub(text: str) -> str:
        return contacts.scrub(request.redact(text))

    text_anchors = anchors.build(_texts(folded, sentinel=sentinel), max_chars=sizes.anchor_chars, redact=request.redact)
    asks = [str(m.get("content") or "") for at, m in enumerate(folded, start=first) if at not in owners and checkpoint.is_owner_row(m, sentinel=sentinel)]
    text = (checkpoint.fallback_text(folded, text_anchors, max_chars=target * 4, redact=scrub, asks=asks) if reply is None
            else pronouns.neutral(contacts.scrub(checkpoint.without_reply(tasks.without_heading(refs.without_heading(reply.text))))))
    system = messages[0] if first else None
    reread = prefix.reread(system) if system is not None and prefix is not None else system
    listing = refs.build(folded, max_chars=sizes.ref_chars, redact=scrub)            # beside the words, never from them: the model cannot drop a ref the pass is about to remove
    started = tasks.build(folded, max_chars=sizes.task_chars, redact=scrub)          # nor merge two turns' background tasks into one
    summary = checkpoint.summary_message(text, "" if reply is None else text_anchors, "\n\n".join(part for part in (listing, started) if part), sentinel=sentinel)
    new = checkpoint.assemble(reread, summary, [messages[i] for i in owners], messages[tail:])
    before = units.estimate_tokens(messages)
    after = units.estimate_tokens(new)
    if after >= before or units.unpaired(new):
        return Result(messages, reason="not smaller", spent=spent, hold=size + sizes.payoff)
    record = CompactionRecord(
        rung="summary", outcome="summarised" if reply is not None else "fallback", after=max(size - (before - after), 0), freed=before - after, kept_owner_rows=len(owners),
        folded=len(folded), levels=levels, fallback=fallback, summariser=spent or None,
        summary_cache_read=int((spent or {}).get("cached_in") or 0), prefix_reread=reread is not system, summary=str(summary["content"]), **common)
    return Result(new, record, tail=tail, spent=spent)


def _cut_short(sizes: numbers.Sizes, messages: list[Msg], size: int, cleared: clear.Cleared | None, cut: str, spent: dict[str, Any], common: dict[str, Any]) -> Result:
    """THE CHECKPOINT RAN PAST ITS CAP OR BEGAN TO REPEAT: its words are thrown away, a half-written list is no memory of the chat. The pass pays what it cost and waits, as for a
    summary that came back no smaller, until the prompt has grown by what a pass could pay for. Rung 1 stands in with whatever it frees, below its payoff too, because a prompt left over
    the trigger only grows; a manual pass has no rung 1 and changes nothing."""
    freed = cleared.freed if cleared is not None else 0
    hold = size - freed + sizes.payoff
    if cleared is None or freed <= 0:
        return Result(messages, reason="not smaller", spent=spent, hold=hold, cut=cut)
    record = CompactionRecord(rung="clear", outcome="cleared", after=size - freed, freed=freed, folded=cleared.count, fallback=f"the checkpoint {'ran past its cap' if cut == runaway.LENGTH else 'began to repeat itself'}, so rung 1 stood in",
                              summariser=spent or None, hold=hold, cut=cut, **common)
    return Result(cleared.messages, record, spent=spent, cut=cut)


def _texts(folded: Sequence[Msg], *, sentinel: bool) -> list[tuple[str, str]]:
    """What the anchor index reads, each with where it came from (`anchors.SAID`, `AGENT`, `TOOL`): the owner's rows, an earlier checkpoint and every call's input were said or acted on;
    a tool's result and a user row nothing vouches for are outside text. A turn's `turn_context` lookup is not read at all."""
    out: list[tuple[str, str]] = []
    for message in folded:
        role = message.get("role")
        if role == "tool" and message.get("name") == CONTEXT_CALL:
            continue                                      # the notes a turn was handed are memory, read again when needed, and no value of the conversation's
        said = checkpoint.is_summary(message) or checkpoint.is_owner_row(message, sentinel=sentinel)
        out.append((anchors.SAID if said else anchors.AGENT if role == "assistant" else anchors.TOOL, str(message.get("content") or "")))
        out.extend((anchors.SAID, str(((call or {}).get("function") or {}).get("arguments") or "")) for call in message.get("tool_calls") or [])
    return out


def _ask(summariser: Summariser, request: Sequence[Msg], target: int, cap: int) -> tuple[Reply | None, dict[str, Any], str]:
    """`(reply, what it cost, why there is no reply)`. A reply that asks for a tool or says nothing is ignored and the model is asked once more; a model that cannot be
    reached or does not answer leaves the deterministic checkpoint."""
    spent: dict[str, Any] = {"calls": 0, "tokens_in": 0, "tokens_out": 0, "cached_in": 0, "units": 0, "latency_ms": 0, "model": ""}
    why = ""
    for _ in range(2):
        try:
            reply = summariser.summarise(request, target=target, cap=cap)
        except SummaryLateError as exc:
            return None, spent, str(exc)                                      # the owner's wait is spent: never asked a second time
        except Exception as exc:                                              # noqa: BLE001 -- anything at all: losing detail beats losing the run
            return None, spent, f"the summariser failed ({type(exc).__name__})"
        spent["calls"] += 1
        for key in ("tokens_in", "tokens_out", "cached_in", "units", "latency_ms"):
            spent[key] += getattr(reply, key)
        spent["model"] = reply.model or spent["model"]
        if reply.called_tool or not reply.text.strip():
            why = "the summariser asked for a tool" if reply.called_tool else "the summariser answered nothing"
            continue
        return reply, spent, ""
    return None, spent, why
