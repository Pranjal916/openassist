"""`/api/v1/proposals`: the inbox for what the system drafts overnight (the skill-learn pass), where the owner decides.

A job only writes a proposal (`core.proposals.proposals`); accepting one is a human act, and here it is the owner's tap. Accepting a skill
draft adds it to the skills registry switched on and grants exactly its bytes (`core.skills.learned.install`); the registry's gate still
holds the daily safety check, and the answer says, in plain words, what the skill still waits for. Dismissing closes it and keeps the fingerprint, so the same task is not proposed again.
"""

from __future__ import annotations

import contextlib
from typing import Any

from fastapi import Body, Depends, HTTPException, Query, Request

from core.api.v1._base import _conn, _writable, guarded
from core.api.v1.account import require_presence
from core.agent.context import persona as persona_mod
from core.memory import ports as memory_errors
from core.memory.factory import service as memory_service
from core.proposals import inbox
from core.security import presenceacts
from core.proposals import proposals as proposals_mod
from core.api.v1 import skills as skills_route
from core.skills import learned, registry
from core.types import new_id

__all__ = ["accept_proposal", "dismiss_proposal", "list_proposals"]


@guarded.get("/proposals")
def list_proposals(request: Request, state: str = Query("new", pattern="^(new|all)$")) -> dict[str, Any]:
    """`{"proposals": [...]}`: the drafts waiting for a decision (`state=new`, the default), or those and the recent ones the owner decided."""
    with contextlib.closing(_conn(request)) as conn:
        rows = proposals_mod.pending(conn) if state == "new" else proposals_mod.recent(conn)
    return {"proposals": [_card(p) for p in rows if p.kind in _KINDS]}


def _card(p: proposals_mod.Proposal) -> dict[str, Any]:
    """`inbox.item`, and for a skill draft with text to show the `sha256` of that text as the bundle's one `SKILL.md` (`learned.shown_digest`):
    what Add it sends back, so the skill added is the one the card drew. "" when the card shows no text, which cannot be added."""
    card = inbox.item(p)
    return {**card, "sha256": learned.shown_digest(card["body"]) if p.kind == "skill" and card["body"].strip() else ""}


#: The kinds the inbox shows: a skill draft (`core.skills.learn`) and a working preference (`core.memory.app.prefs`).
_KINDS = ("skill", "preference")


def _decide(request: Request, proposal_id: int, decide) -> proposals_mod.Proposal:
    with contextlib.closing(_writable(request)) as conn:
        try:
            return decide(conn, proposal_id)
        except LookupError:
            raise HTTPException(404, {"error": "no_such_proposal", "detail": "No proposal by that id."}) from None
        except (ValueError, proposals_mod.NotApplied) as exc:
            raise HTTPException(409, {"error": "already_decided", "detail": str(exc)}) from None
        except proposals_mod.NotAuthorised as exc:
            raise HTTPException(403, {"error": "not_authorised", "detail": str(exc)}) from None


def _accept_preference(request: Request, found: proposals_mod.Proposal) -> dict[str, Any]:
    """Accept a working preference: its rule added to `PERSONA.md` under "How to work with me", one approved and
    revertible write under its own trace, and then the decision. A note that would pass its cap answers 409 and the
    proposal waits; a decision that cannot be recorded (a dismiss landed first) takes the line back out."""
    rule = str(found.payload.get("rule") or "")
    trace = new_id()
    with contextlib.closing(_writable(request)) as conn:
        try:
            memory_service(conn).append_preference(rule, cap_bytes=persona_mod.persona_bytes(), trace_id=trace)
        except memory_errors.MemoryServiceError as exc:
            raise HTTPException(409, {"error": "not_written", "detail": str(exc)}) from None
    try:
        decided = _decide(request, found.id, proposals_mod.accept)
    except HTTPException:
        with contextlib.closing(_writable(request)) as conn:
            memory_service(conn).revert_trace(trace)
        raise
    return {"proposal": inbox.item(decided), "installed": None,
            "says": "Added to how I work with you. I read it at the start of every conversation."}


@guarded.post("/proposals/{proposal_id}/accept", dependencies=[Depends(skills_route.owner_present)])
def accept_proposal(proposal_id: int, request: Request, body: object = Body(None)) -> dict[str, Any]:
    """Accept a skill draft: record the decision, then add the skill switched on and granted. The body is `{"sha256"}`, the digest the card
    showed (`_card`): a draft whose text is not that, or that has none, answers 409 and waits. Only the owner at the screen accepts
    (`owner_present`: their signed-in session on this page, no bearer). `installed` names the skill, and `says` is the sentence to show, naming
    what it still waits for (`skills.waiting_words`). The decision is recorded only if the add works: a draft that cannot be added leaves the proposal
    waiting and answers 409 with the reason; a decision that cannot be recorded (a dismiss landed first) takes the added skill back."""
    with contextlib.closing(_conn(request)) as peek:
        found = proposals_mod.get(peek, proposal_id)
    if found is None:
        raise HTTPException(404, {"error": "no_such_proposal", "detail": "No proposal by that id."})
    if found.status != proposals_mod.PENDING:
        raise HTTPException(409, {"error": "already_decided", "detail": f"This proposal was already {found.status}."})
    if found.kind == "preference":
        return _accept_preference(request, found)
    # A SKILL DRAFT IS ADDED SWITCHED ON: a standing permission, so the password (rt-31). A preference is a note, and never asks.
    require_presence(request, high_stakes=True, act=presenceacts.learned_skill(inbox.item(found)["title"]))
    shown = body.get("sha256") if isinstance(body, dict) else None
    if not isinstance(shown, str) or not shown:
        raise HTTPException(409, {"error": "not_installable", "detail": learned.CHANGED})
    with contextlib.closing(_writable(request)) as conn:
        try:
            skill = learned.install(conn, found, shown)
        except learned.NotInstallable as exc:
            raise HTTPException(409, {"error": "not_installable", "detail": str(exc)}) from None
    try:
        decided = _decide(request, proposal_id, proposals_mod.accept)
    except HTTPException:    # a dismiss landed between the add and the decision: the skill is not left installed under a closed proposal
        with contextlib.closing(_writable(request)) as conn:
            learned.uninstall(conn, skill)
        raise
    with contextlib.closing(_conn(request)) as conn:
        waits = skills_route.waiting_words(registry.waiting(conn, skill.bundle_sha256))
    return {"proposal": inbox.item(decided), "installed": {"name": skill.name, "enabled": skill.enabled},
            "says": " ".join([f"Added the skill {skill.name} and switched it on.", *waits])}


@guarded.post("/proposals/{proposal_id}/dismiss")
def dismiss_proposal(proposal_id: int, request: Request, body: object = Body(None)) -> dict[str, Any]:
    """Dismiss a draft: it is closed and not proposed again. An optional `{"note"}` is kept with it."""
    note = body.get("note") if isinstance(body, dict) else None
    if note is not None and not isinstance(note, str):
        raise HTTPException(422, {"error": "bad_note", "detail": "note is a sentence"})
    return {"proposal": inbox.item(_decide(request, proposal_id, lambda c, i: proposals_mod.dismiss(c, i, note=(note or "")[:500] or None)))}
