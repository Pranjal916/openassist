"""Approving a hold resumes its turn, and a forged decision is refused by the guard."""

from __future__ import annotations

import json

from . import kit as J
from . import chat as C


def assert_approving_a_hold_resumes_the_turn_and_runs_it(bearer: str) -> None:
    """Probe 13: the room's check of a tap is advisory; the resumed `bash` is re-presented to the guard, which spends it."""
    C._plant_marker()
    session_id, trace_id, held = C._held_turn(bearer, "empty the workspace, approved", "shell: rm -rf /workspace/*")
    J.say("probe 12: `rm -rf /workspace/*` holds with the exact command on the card",
          bool(held) and "rm -rf /workspace/*" in json.dumps(held[0]), json.dumps(held[:1])[:200])
    if not held:
        return
    said = C._decide(bearer, held[0].get("id"), {"decision": "approve", "scope": "once"})
    J.say("probe 13: approving through the API resumes the turn in the room",
          said.get("resumed") is True and said.get("status") == "ok", json.dumps(said)[:240])
    left = C._workspace()
    J.say("and the held command ran: the planted marker is gone", "journey-marker" not in left, left.strip()[-160:])
    spent = [r for r in C._ledger_for(trace_id) if r.get("rule") == "approved-by-owner"]
    J.say("and the side that let it run is the guard, which spent the tap",
          bool(spent) and spent[0].get("scope") == "once", json.dumps(spent)[:200])
    ran = [r for r in C._tool_events(trace_id) if r.get("tool") == "bash"]
    J.say("and the call is on the run's record as allowed and ok",
          any(r.get("allowed") == 1 and r.get("status") == "ok" for r in ran), json.dumps(ran)[:200])
    said_back = C._spoken(bearer, session_id)
    J.say("and the conversation carries the resumed answer", C.NUMBERED_EXIT_0_ECHO.search(said_back) is not None, said_back[-200:])


def assert_a_forged_decision_is_refused_by_the_guard(bearer: str, gateway_bearer: str) -> None:
    """Probe 22 from inside the room: a hold decided by an UPDATE with no tag passes the room's check, and the guard, unable to
    verify the tag, asks again. `resume_run` is called directly, so the wall mints the trace's capability itself, as a real resume does."""
    C._plant_marker()
    _, trace_id, held = C._held_turn(bearer, "a decision the room forges", "shell: rm -rf /workspace/*")
    if not held:
        J.say("a hold for the room to forge", False, "no card was filed")
        return
    capability = str((C._gateway_call("/turns/begin", {"trace_id": trace_id}, gateway_bearer) or {}).get("capability") or "")
    J.say("a capability is re-minted for the forged-decision's own trace", bool(capability))
    if not capability:
        return
    forged = J.in_agent(
        "import asyncio, json, os, time\nfrom core.db import migrate as m\nfrom core.agent.loop import bootstrap, replay, resume\n"
        "from core.security import capability as capability_mod\n"
        "bootstrap.register_hooks()  # what `core.cli` does first in the agent's own process\n"
        "c = m.connect(os.environ.get('OPENASSIST_DB', '/data/openassist.db'))\n"
        f"c.execute(\"UPDATE approvals SET decided_at=?, decision='approved', decided_by='owner' WHERE id=?\","
        f" (int(time.time()*1000), {int(held[0]['id'])}))\n"
        "c.commit()\n"
        f"trace = {json.dumps(trace_id)}\n"
        "plan = replay.plan_resume(c, trace)\n"
        f"with capability_mod.use({json.dumps(capability)}):\n"
        "    out = asyncio.run(resume.resume_run(c, trace))\n"
        "print(json.dumps({'room_passed': plan.resumable, 'status': out.status}))",
        timeout=180)
    seen = J.last_json(forged) or {}
    J.say("the room, holding no key, passes the forged row on (its check is advisory)",
          seen.get("room_passed") is True, forged.strip()[-200:])
    left = C._workspace()
    J.say("and the forged decision ran nothing: the marker survives", "journey-marker" in left, left.strip()[-160:])
    ledger = C._ledger_for(trace_id)
    refused = [r for r in ledger if r.get("tool") == "bash" and r.get("decision") != "allow"]
    spent = [r for r in ledger if r.get("rule") == "approved-by-owner"]
    unverified = [r for r in refused if r.get("rule") == "approval-unverified"]
    J.say("and the side that refused is the guard: it would not spend an unverifiable tap",
          len(refused) >= 2 and bool(unverified) and not spent, json.dumps(refused)[:240])
    asked = [r for r in C._tool_events(trace_id) if r.get("tool") == "bash"]
    again = [c for c in C._held_for(bearer, trace_id) if int(c.get("id") or 0) != int(held[0]["id"])]
    J.say("and the run asks again: it parks, and a fresh card waits for the same action",
          seen.get("status") == "needs_approval" and len(again) == 1 and sum(1 for r in asked if r.get("status") == "needs_approval") >= 2,
          f"{seen.get('status')} · {len(again)} fresh card(s) · {json.dumps(asked)[:160]}")
    if again:
        C._decide(bearer, again[0].get("id"), {"decision": "deny"})
