"""The recall probe: what a conversation still knows after one summary pass."""

from __future__ import annotations

from core.compaction.adapters import loop as loop_adapter
from core.compaction.domain import anchors, checkpoint
from tests.compaction.fakes import SYSTEM, Stub, ask, call, owner

WINDOW = 32_768
TURNS = 30

#: What the owner said, by the exchange it was said in: those before `KEPT_FROM` fall out of the owner-row budget and live on in the checkpoint's words, the
#: next stay real rows, and those from `TAIL_FROM` are in the tail.
OWNER_FACTS = {1: "the whole layout budget is two thousand dollars", 4: "no soldering in the loft on a Wednesday",
               7: "the track curves have to be wide, never tight", 10: "Dana wants every siding kept short",
               13: "the old workbench goes to the tool library", 16: "the loft hatch should swing up onto the landing",
               20: "keep the soldering bench by the west window", 27: "the air compressor must run under 44 decibels"}
KEPT_FROM, TAIL_FROM = 13, 24
#: What an answer said, by exchange: only the checkpoint's words carry these.
ANSWER_FACTS = {2: "the main baseboard will be 2.4 metres long", 5: "the storage shelf moves to the north wall", 8: "the two sidings become a single yard",
                11: "the hills are painted Sage Green", 14: "the control panel moves to the left of the yard",
                17: "the cable duct runs along the east wall"}
#: What a tool returned, by exchange: ids, a link, an error and a path the checkpoint paraphrases away, so only the anchor index carries them.
TOOL_FACTS = {3: "INV-20417", 9: "https://orders.example.org/layout/ORD-26-04417", 15: "PermissionError: plan-v2.pdf is locked", 18: "/srv/share/layout/plan-v3.pdf"}
#: What a tool returned that the index does not take from a result (`anchors._SAID_ONLY`): an amount and a date, which the checkpoint's words keep because the open work uses them.
TOOL_KEPT = {6: "$1,240.50", 12: "2026-12-03"}
TOOLS = {**TOOL_FACTS, **TOOL_KEPT}

#: The checkpoint the summariser answers: the template's headings, the early requirements and every decision in its own words, the tool work without its values.
CHECKPOINT = """## Objective
Plan the model railway layout in the loft with Example Hobby Shop so work can start in January.
## Owner's requirements
- The whole layout budget is two thousand dollars.
- No soldering in the loft on a Wednesday.
- The track curves have to be wide, never tight.
- Dana wants every siding kept short.
## Decisions
- The main baseboard will be 2.4 metres long.
- The storage shelf moves to the north wall.
- The two sidings become a single yard.
- The hills are painted Sage Green.
- The control panel moves to the left of the yard.
- The cable duct runs along the east wall.
## Done
1. Looked up the shop's invoice, the deposit, the order page, the start date, the shop's contact and the plan file [tool: bash]
## Work state
- Waiting on the shop's revised quote.
## Next move
- Confirm the parts list with the owner.
## Corrections
- none
## References
- Example Hobby Shop: deposit $1,240.50, start 2026-12-03"""


def _pad(seed: str, chars: int) -> str:
    """Words that carry no fact and match no anchor pattern."""
    words = ("we went over the track layout again and talked through the order of the work so nothing is decided twice " + seed + " ").split()
    out: list[str] = []
    while len(" ".join(out)) < chars:
        out.append(words[len(out) % len(words)])
    return " ".join(out)


def history() -> list[dict]:
    """The system message, then `TURNS` exchanges: the owner's message, and an answer (through a tool on the exchanges of `TOOLS`)."""
    out = [dict(SYSTEM)]
    for n in range(TURNS):
        said = OWNER_FACTS.get(n)
        out.append(owner((f"Note that {said}. " if said else "") + _pad(f"owner {n}", 600), seq=n + 1))
        if n in TOOLS:
            out += [{"role": "assistant", "content": "", "tool_calls": [call(f"call_{n}", "bash", command=f"cat layout/step-{n}.txt")]},
                    {"role": "tool", "tool_call_id": f"call_{n}", "name": "bash", "content": f"found: {TOOLS[n]}\n" + _pad(f"output {n}", 2_000)}]
        answer = ANSWER_FACTS.get(n)
        out.append({"role": "assistant", "content": (f"Agreed: {answer}. " if answer else "") + _pad(f"answer {n}", 3_000)})
    return out


def _probe():
    messages = history()
    result, stub = ask(messages, window=WINDOW, caller="overflow", summariser=Stub(CHECKPOINT), redact=loop_adapter.redact)
    out = result.messages
    summary = next(m["content"] for m in out if checkpoint.is_summary(m))
    tail = out[len(out) - (len(messages) - result.tail):]
    kept = [m["content"] for m in out[2:len(out) - len(tail)]]
    return result, stub, summary, kept, [str(m.get("content") or "") for m in tail]


def test_the_history_is_sixty_turns_with_twenty_planted_facts():
    messages = history()
    turns = [m for m in messages if m["role"] == "user" or (m["role"] == "assistant" and m.get("content"))]
    assert len(turns) == 2 * TURNS == 60
    assert len(OWNER_FACTS) + len(ANSWER_FACTS) + len(TOOLS) == 20
    for fact in [*OWNER_FACTS.values(), *ANSWER_FACTS.values(), *TOOLS.values()]:
        assert sum(fact in str(m.get("content")) for m in messages) == 1, fact
    assert not any(value in CHECKPOINT for value in TOOL_FACTS.values()), "the checkpoint keeps no exact value, so the anchors are what is tested"


def test_one_forced_summary_pass_keeps_every_fact_in_the_checkpoint_the_anchors_a_kept_owner_row_or_the_tail():
    result, stub, summary, kept, tail = _probe()
    assert result.record is not None and (result.record.rung, result.record.outcome) == ("summary", "summarised") and len(stub.requests) == 1
    where = {fact: [name for name, texts in (("checkpoint", [summary]), ("owner row", kept), ("tail", tail)) if any(fact.casefold() in t.casefold() for t in texts)]
             for fact in [*OWNER_FACTS.values(), *ANSWER_FACTS.values(), *TOOLS.values()]}
    lost = [fact for fact, places in where.items() if not places]
    assert not lost, f"lost in the pass: {lost}"


def test_each_kind_of_fact_comes_through_where_it_should():
    result, _, summary, kept, tail = _probe()
    index = summary[summary.index(anchors.HEADING):]
    assert all(value in index for value in TOOL_FACTS.values()), "a tool's ids, links, errors and paths are in the anchor index"
    assert not any(value in index for value in TOOL_KEPT.values()), "a result's amounts and dates are the checkpoint's words to keep, not the index's"
    rows, recent = "\n".join(kept), "\n".join(tail)
    for n, fact in OWNER_FACTS.items():
        place = "checkpoint" if n < KEPT_FROM else "owner row" if n < TAIL_FROM else "tail"
        found = "owner row" if fact in rows else "tail" if fact in recent else "checkpoint" if fact.casefold() in summary.casefold() else "nowhere"
        assert found == place, (n, fact, found)
    assert result.record.kept_owner_rows == len(kept)
    assert not any(fact in "\n".join([*kept, *tail]) for fact in ANSWER_FACTS.values()), "an answer's prose is folded: only the checkpoint carries it"
