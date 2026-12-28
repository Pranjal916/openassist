"""Whether a decided cloud-grant row may resume a run that paused before anything was sent. Pure.

Checks in order: decided, signed, the rule, the word. The signature comes first so a forged `denied`
cannot steer; the rule must be one of `GATE_RULES` (the tag does not cover it); any word but `approved` is
refused. The refusal never echoes the stored word, which the agent can write.

The key is in `console.env` and `sentinel.env`, not `agent.env`, so `decision_mac.matches` only verifies
where it is held. The tap path signs and plans in the console; `openassist resume` and crash recovery bind
where their process holds the key (jobs never file a cloud ask, so a job gate row is forged); answer-here
in the agent is advisory. Residual risk: a keyless resume of a forged row, closed when state leaves the agent.
"""

from __future__ import annotations

from core.security import decision_mac

__all__ = ["refusal", "why_unverified", "CALL_REMEDY", "GATE_RULES", "GRANT_REMEDY"]

#: The two questions `audit.file_cloud_ask` files at the gate: the tier's, and the flagged-note stop's (`audit.SENSITIVE_ASK_RULE`).
GATE_RULES = frozenset({"cloud-ask-needs-grant", "sensitive-note-leaving-the-box"})

#: The tail for a held call: the card can be filed again by the call that was held.
CALL_REMEDY = "an approval given before approvals covered a call's content has to be asked for again"

#: The tail for a gate: a decided card answers 409 and nothing re-files a gate.
GRANT_REMEDY = ("the run stays paused and this card cannot be tapped again, so stop the run "
                "and ask again")


def why_unverified(row: dict, what: str, remedy: str) -> str:
    """The sentence for a decided row this process cannot verify; `what` names it, `remedy` says what next."""
    return (
        f"approval #{row['id']} carries no signature this process can verify for the {what} "
        f"on record, so it is not treated as decided — {remedy}. Measured: decided_mac "
        f"{'is absent' if not row.get('decided_mac') else 'does not match this row'}"
        f"; the key is {'set' if decision_mac.key() else 'not set'} here.")


def refusal(gate: dict, *, sending_refused: bool) -> str | None:
    """The sentence that stops a resume on this gate row, or None when it may go ahead."""
    if not gate.get("decided_at"):
        return f"paused for a cloud grant nobody has decided yet (approval #{gate['id']})"
    if not decision_mac.matches(gate):
        said = why_unverified(gate, "cloud grant", GRANT_REMEDY)
        if gate.get("decided_mac") and gate.get("route_sha256") is not None:
            if decision_mac.matches({**gate, "route_sha256": ""}):
                said += (" The tag verifies over no route, so it predates route binding.")
            else:
                said += " The tag also covers the run's ns, tier and route."
        return said
    if gate.get("rule") not in GATE_RULES:
        return (f"approval #{gate['id']} is at the cloud-grant gate but is not a question about the cloud, so it is not treated as "
                f"the user's answer to one — {GRANT_REMEDY}")
    word = gate.get("decision")
    if word == "denied":
        if sending_refused:
            return None
        return f"the cloud grant this run paused for was denied (approval #{gate['id']})"
    if word != "approved":
        return (f"the cloud grant this run paused for was not approved (approval "
                f"#{gate['id']} records a decision other than 'approved')")
    return None
