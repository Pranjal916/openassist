"""`/api/v1/skills`: the skills the owner added (a learned draft accepted on Today, a plugin's skills accepted on its card), each with its
on/off switch, which only the owner at the screen may use (`owner_present`). Off turns its row off and takes back the grant of its bytes
(`core.skills.grants`, the policy overlay's `skills`); on grants them again only when a card of theirs accepted them, the card said they load,
and the daily check has not flagged them. A row says in plain words what it still waits for (`waiting`: the daily
safety check and when it next runs, a flag the check raised, its files), so a switch that is on never reads as a skill in force. Bundled
skills are not rows here: their grant is their policy pin, and nothing at runtime switches them. These routes are the owner's: the agent
holds no bearer that opens them (`tests/skills/test_skill_grant_walls.py`).
"""

from __future__ import annotations

import contextlib
import logging
import time
from datetime import datetime
from typing import Any

from fastapi import Body, Depends, HTTPException, Query, Request

from core.api.v1._base import _conn, _writable, cookie_proves_it, guarded, same_origin, supplied_token
from core.api.v1.account import require_presence
from core.security import presenceacts
from core.jobs.scheduler import schedule as schedule_mod
from core.skills import grants, registry

__all__ = ["list_skills", "switch_skill", "waiting_words", "owner_present"]

log = logging.getLogger(__name__)

#: Why a grant needs the owner at the screen.
NOT_PRESENT = ("Accepting a draft or switching a skill on changes what the assistant is told, so it is done in the browser by the signed-in "
               "owner, from this page. A bearer token cannot do it.")


def owner_present(request: Request) -> None:
    """A signed-in browser session on this very page, and no bearer: the owner at the screen (as `channels.owner_present` asks of an enrolment)."""
    if supplied_token(request) or not cookie_proves_it(request) or not same_origin(request):
        raise HTTPException(403, {"error": "owner_not_present", "detail": NOT_PRESENT})


#: The scheduled job that reviews skills (`config/schedule.json`, `core.jobs.security.review_all`).
REVIEW_JOB = "security-review"


def _next_review() -> str:
    """When the daily safety check next runs, as a person reads it ("at 07:30 America/Los_Angeles"), or "" when the schedule cannot say."""
    try:
        job = next((j for j in schedule_mod.load_jobs() if j.name == REVIEW_JOB and j.enabled), None)
        if job is None:
            return ""
        when = schedule_mod.next_after(job, int(time.time() * 1000))
    except Exception as exc:                                              # noqa: BLE001 - a missing time is a shorter sentence, never a 500
        log.warning("skills: the next safety check could not be read (%s)", exc)
        return ""
    if when is None:
        return ""
    # TODO: say it in the owner's `assistant.tz` once that lands; until then the zone is the job's own, as config/schedule.json sets it.
    moment = datetime.fromtimestamp(when / 1000, job.zone)
    return f" It next runs {moment:%A} at {job.at} ({job.tz} time)."


def waiting_words(codes: list[str]) -> list[str]:
    """`registry.waiting`'s codes as the sentences a row shows."""
    said = {
        registry.SWITCHED_OFF: "It is switched off.",
        registry.FLAGGED: "The safety check flagged it, so it is not used. Remove it, or ask for a fixed version.",
        registry.NOT_GRANTED: "It is not granted on this machine. Switch it off and on again to grant it.",
        registry.NOT_ON_DISK: "Its files changed or are missing, so it is not used until it is added again.",
    }
    out = []
    for code in codes:
        if code == registry.SAFETY_CHECK:
            out.append("Waiting for the daily safety check, which reads every new skill before the assistant may use it." + _next_review())
        elif code in said:
            out.append(said[code])
    return out


def _row(conn, skill: registry.Skill) -> dict[str, Any]:
    """A skill as the list shows it. `held` is why a switch that is off cannot be turned on (no card of the owner's added it, it carries
    scripts, the daily check flagged it), else null; `waiting` is what a skill that is on still waits for."""
    found = grants.record(skill.name, skill.bundle_sha256)
    held = ("It was not added from a card you saw, so it cannot be switched on. Add it again from its card." if found is None
            else "It carries scripts, which are listed and never loaded, so it stays off." if not found.get("loads")
            else "The daily safety check flagged it, so it stays off. Remove it, or add a fixed version." if found.get("flagged") else None)
    codes = [c for c in registry.waiting(conn, skill.bundle_sha256) if c != registry.SWITCHED_OFF]
    return {"sha": skill.bundle_sha256, "name": skill.name, "source": skill.source, "enabled": skill.enabled,
            "waiting": waiting_words(codes) if skill.enabled else [], "held": held}


@guarded.get("/skills")
def list_skills(request: Request, source: str | None = Query(None, max_length=200)) -> dict[str, Any]:
    """`{"skills": [{sha, name, source, enabled, waiting}]}`: every registered skill, or those of one `source` (`authored`, `plugin:<name>`).
    `waiting` is the sentences a skill that is on still waits on, empty when a run is offered it (and for one that is off)."""
    with contextlib.closing(_conn(request)) as conn:
        rows = [s for s in registry.all_skills(conn) if not s.superseded_by and (source is None or s.source == source)]
        return {"skills": [_row(conn, s) for s in rows]}


@guarded.put("/skills/{sha}/enabled", dependencies=[Depends(owner_present)])
def switch_skill(sha: str, request: Request, body: object = Body(...)) -> dict[str, Any]:
    """`{"enabled": bool}`: the owner's switch for one skill, by its bundle hash, from their browser on this page (`owner_present`). Off turns
    the row off and takes the grant back, always. On grants again only what a card of theirs accepted, that its card said loads and the daily
    check has not flagged (`grants.switch`): 409 `held_back` with the sentence otherwise. 404 `no_such_skill`; 422 for a body that is not a
    bool; 503 `not_written` when the grant could not be written (an off has still turned the row off)."""
    enabled = body.get("enabled") if isinstance(body, dict) else None
    if not isinstance(enabled, bool):
        raise HTTPException(422, {"error": "bad_switch", "detail": "enabled is true or false"})
    # A SKILL SWITCHED ON IS A STANDING PERMISSION: the password, as for a tool's Allow (rt-31). Off never asks. The sheet names the skill.
    if enabled:
        with contextlib.closing(_conn(request)) as peek:
            named = registry.get(peek, sha)
        require_presence(request, high_stakes=True, act=presenceacts.skill_on(named.name) if named is not None else None)
    with contextlib.closing(_writable(request)) as conn:
        skill = registry.get(conn, sha)
        if skill is None:
            raise HTTPException(404, {"error": "no_such_skill", "detail": "No skill by that hash."})
        if not enabled:
            registry.set_enabled(conn, sha, False)
        try:
            grants.switch(skill.name, skill.bundle_sha256, enabled)
        except (grants.NotAccepted, grants.HeldBack) as exc:
            raise HTTPException(409, {"error": "held_back", "detail": str(exc)}) from None
        except (OSError, ValueError) as exc:
            raise HTTPException(503, {"error": "not_written", "detail": f"The skill's grant could not be written ({exc})."}) from None
        if enabled:
            registry.set_enabled(conn, sha, True)
        return {"skill": _row(conn, registry.get(conn, sha) or skill)}
