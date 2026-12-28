"""What a routing decision reads as: the words, separate from `router.py`'s deciding. Ids are stable records;
their sentences are copy (`test_every_rule_id_has_words`)."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from core.types import Route

#: Every rule id this file mints, in plain words. Ids stay on the run row, Audit and `--explain`; a
#: conversation shows these. A rule without an entry fails `test_every_rule_id_has_words`.
RULE_WORDS: dict[str, str] = {
    "ns-explicit": "brain picked by you",
    "policy-no-cloud": "this turn stays on this machine",
    "refuse-no-model": "no chat model is set — see Settings → Models",
    "refuse-kept-here": "this stays on this machine and no local model is installed — see Settings → Models",
    "provider-explicit": "you picked this model",
    "chain": "the chain you set — {detail}",
    # Legacy: run rows written before the chain carry this rule, and still read in words.
    "chat-model": "the chat model you set — {detail}",
    "answered-here": "you kept this on the machine — answered by {detail}",
    "RESUME": "picked up from its checkpoint",
    "tools-narrowed": "tools limited to reading your memory ({detail})",
}


def rule_name(rule: str) -> str:
    """A fired rule reduced to its name: `cloud-never(personal)` and `R1:cloud-never(personal)` both give
    `cloud-never`. The detail is cut first, since it can hold a colon (`local-model(qwen2.5:7b-instruct)`).
    """
    return (rule or "").split("(", 1)[0].rsplit(":", 1)[-1]


def rule_detail(rule: str) -> str:
    _, _, tail = str(rule).partition("(")
    return tail.rstrip(")").strip()


def route_words(rules_fired: tuple[str, ...] | list[str]) -> str:
    """The fired rules as one sentence for a chat trace, in firing order with ids stripped; an unknown id
    renders raw, so a new rule is visible before it earns words."""
    parts: list[str] = []
    for rule in rules_fired or []:
        words = RULE_WORDS.get(rule_name(rule), rule)
        # A rule carries its own detail (`interactive-floor(mid)`); `{detail}` lets a sentence ask for it.
        if "{detail}" in words:
            words = words.format(detail=rule_detail(rule) or "it")
        parts.append(words)
    # De-duplicate while keeping order: a rule can still fire twice in one route.
    seen: set[str] = set()
    unique = [p for p in parts if not (p in seen or seen.add(p))]
    return " · ".join(unique)


def explain(route_: Route) -> str:
    """What `--explain` prints."""
    verdict = "ALLOWED" if route_.allowed else "REFUSED"
    lines = [
        f"  route       {verdict}  {route_.adapter}/{route_.model or '-'}  "
        f"ns={route_.ns}",
        f"  caps        {route_.caps.max_tokens} tokens · {route_.caps.max_tool_calls} tool calls "
        f"· {route_.caps.max_wall_clock_s:.0f}s",
        f"  local_only  {route_.local_only}    needs_approval  {route_.needs_approval}",
        "  rules fired " + (" -> ".join(route_.rules_fired) or "(none)"),
    ]
    if route_.reason:
        lines.append(f"  reason      {route_.reason}")
    return "\n".join(lines)
