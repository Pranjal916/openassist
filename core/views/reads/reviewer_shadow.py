"""The reviewer's shadow count: what the reviewer would have allowed in Auto, against what the owner decided.
NOTHING ACTS ON IT. Decision 13 stands ("no model decides"); this only counts, so the owner can see whether letting the reviewer answer
three kinds of ask would ever have said yes where they said no.

The three kinds the design names: `outside-span-asks` on a `spawn` brief, `outbound-string-asks` on a plugin's tool (`mcp__…`), and
`fetch-url-not-issued`. "Would allow" is the critic's stored concurrence (`approvals.critic_verdict = 'concur'`): the reviewer may only
ever say "allow once", so a challenge or no review is the card the owner already gets. `in_auto` counts the cards of chats whose mode is
Auto now (`sessions.permission_mode`; a card does not record the mode it was filed under). `ready` is step 2's bar: no disagreement over at
least `READY_CARDS` cards."""

from __future__ import annotations

import sqlite3

__all__ = ["READY_CARDS", "RULES", "count"]

#: Each rule the reviewer could answer in Auto, and the tools it may answer it on (`None`: any).
RULES: dict[str, tuple[str, ...] | None] = {"outside-span-asks": ("spawn",), "outbound-string-asks": ("mcp__",), "fetch-url-not-issued": None}
READY_CARDS = 50

_SQL = ("SELECT a.rule, a.tool, a.critic_verdict, a.decision, s.permission_mode FROM approvals a "
        "LEFT JOIN runs r ON r.trace_id = a.trace_id LEFT JOIN sessions s ON s.id = r.conversation_id "
        "WHERE a.decided_at IS NOT NULL AND a.rule IN ({})")


def _answerable(rule: str, tool: str) -> bool:
    tools = RULES.get(rule, ())
    return tools is None or any(tool == t or (t.endswith("__") and tool.startswith(t)) for t in tools or ())


def count(conn: sqlite3.Connection) -> dict:
    """`{cards, in_auto, would_allow, would_allow_owner_denied, by_rule, ready}` over every decided card of the three kinds."""
    by_rule = {rule: {"cards": 0, "would_allow": 0, "would_allow_owner_denied": 0} for rule in RULES}
    cards = in_auto = 0
    rows = conn.execute(_SQL.format(", ".join("?" for _ in RULES)), tuple(RULES)).fetchall()
    for rule, tool, verdict, decision, mode in rows:
        if not _answerable(str(rule), str(tool or "")):
            continue
        cards += 1
        in_auto += mode == "auto"
        one = by_rule[rule]
        one["cards"] += 1
        if verdict == "concur":
            one["would_allow"] += 1
            one["would_allow_owner_denied"] += decision == "denied"
    would = sum(r["would_allow"] for r in by_rule.values())
    denied = sum(r["would_allow_owner_denied"] for r in by_rule.values())
    return {"cards": cards, "in_auto": in_auto, "would_allow": would, "would_allow_owner_denied": denied, "by_rule": by_rule,
            "ready": cards >= READY_CARDS and denied == 0}
