"""OpenAssist changing OpenAssist: the four operations, and the one line they must not cross.

Both lanes (the local adapter's tool loop and the cloud agent's MCP bridge) call this module, so there is one
idea of what a settings write is.

The line: a settings write stays inside the box, so it flows with an audit trail, except that a lever which
lets a run spend more than it could a moment ago pauses for the tap; "audit it afterwards" arrives after the
money is gone. Lowering a cap needs no permission. Every `models.*` lever is out of reach (`DENIED`):
unwatched work runs on some, and the vault counts every model they name as one the owner chose
(`hostd/chosen.py`, rt-75).

The four rails (API-key rule, credential boundary, loopback bearer, approval chokepoint) are files and code,
not `settings` rows, so no tool here reaches them. `DENIED` names the settings-shaped levers kept out of reach
anyway.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass, field
from core.config import routing as dial_mod
from core.security import presence as presence_mod
from core.settings import store as settings_mod

__all__ = ["Change", "AGENT", "SPEND_WIDENING", "MODE_WIDENING", "DENIED", "read_settings",
           "plan_setting", "apply_setting"]

#: What a settings row says when an agent wrote it, distinct from `cli` so provenance can tell the two apart.
AGENT = "agent"

#: Levers whose increase lets a run spend more. Named, not derived from the `caps` group, so a new non-spend
#: member cannot silently widen this rule.
SPEND_WIDENING = frozenset({
    # The daily ceiling on metered calls: raising it needs a tap, lowering it flows.
    "caps.metered_budget_usd_per_day",
})

#: Levers whose widening lets the assistant's later calls run without a card (the new chat's mode, in
#: `presence.SETTING_RULES` order). Widening waits for the owner's tap; narrowing flows.
MODE_WIDENING = frozenset({settings_mod.MODE_KEY})

#: Levers no tool may touch at any value: `ask.*` (a model moving `deny` back to `ask` would switch the
#: chokepoint off); `retention.days` and `retention.logs_days` (lowering them makes the next prune delete kept
#: text or the record of what the tool did, which cannot be undone); `models.background` (it picks the model
#: unwatched helpers spend on, invariant 6).
DENIED = frozenset({"ask.read", "ask.write", "ask.send", "ask.spend", "ask.shell", "ask.private", "ask.unattended",
                    "models.background", "models.utility", "models.summariser",
                    # The vault counts every model a `models.*` lever names as one the owner chose: a tool moving one would choose for them.
                    "models.chain", "models.reader_class", "models.reviewer", "models.embedder", "models.embedder_on",
                    # Thinking is billed as output: a tool raising a role's effort would spend for them.
                    *(f"models.effort.{role}" for role in dial_mod.EFFORT_AUTO),
                    "retention.days", "retention.logs_days", "ntfy.topic",
                    # Whether the first-run steps are done: it ends the first-run grace (`core/security/firstrun.py`), which is the owner's to end.
                    "setup.state"})

#: The refusal a denied lever gives when it is not the `ask.*` one.
_DENIED_BECAUSE = {
    "models.background": ("models.background is not a lever a tool may move. It picks the model "
                          "background tasks run on while nobody is watching, and that is the "
                          "user's to choose, in Settings → Models."),
    "models.utility": ("models.utility is not a lever a tool may move. It picks the model small chores run on while nobody is watching, "
                       "and that is the user's to choose, in Settings → Models."),
    "models.summariser": ("models.summariser is not a lever a tool may move. It picks the model that is sent a whole conversation to summarise it, and that is the "
                          "user's to choose, in Settings → Models."),
    **{key: (f"{key} is not a lever a tool may move. It names a model your words are sent to, and the vault counts it as one you "
                  "chose; that is yours to choose, in Settings → Models.")
       for key in ("models.chain", "models.reader_class", "models.reviewer", "models.embedder", "models.embedder_on")},
    **{f"models.effort.{role}": (f"models.effort.{role} is not a lever a tool may move. It decides how much a model thinks on this job, which is billed "
                                 "as output, so it is yours to choose, in Settings → Models.") for role in dial_mod.EFFORT_AUTO},
    "retention.days": ("retention.days is not a lever a tool may move. Turning it down hides "
                       "every later call's words from the user and has the nightly prune "
                       "delete the text already kept, which cannot be undone, so it is the "
                       "user's to choose, in Settings → Data."),
    "retention.logs_days": ("retention.logs_days is not a lever a tool may move. It decides how long runs and their traces are kept before the nightly prune "
                            "deletes them, and a tool lowering it would delete the record of what it did, which cannot be undone, so it is the user's to choose, "
                            "in Settings → Data."),
    "ntfy.topic": ("ntfy.topic is not a lever a tool may move. It is where the chain "
                   "check's break alert goes, so moving it could silence that alert; it is "
                   "the user's to choose, in Settings → Notifications."),
}


@dataclass
class Change:
    """What a requested change is, before anything has happened.

    Separate from doing it, so the approval card and the write after the tap cannot disagree.
    """

    key: str
    #: `None` on a read or a refusal.
    value: object = None
    was: object = None
    #: `flow` | `pause` | `refuse`
    verdict: str = "flow"
    why: str = ""
    notes: list[str] = field(default_factory=list)

    @property
    def allowed(self) -> bool:
        return self.verdict != "refuse"

    def to_dict(self) -> dict:
        return {"key": self.key, "value": self.value, "was": self.was,
                "verdict": self.verdict, "why": self.why, "notes": list(self.notes)}


def read_settings(conn: sqlite3.Connection, *, group: str = "",
                  conversation: str | None = None) -> list[dict]:
    """Every lever the agent may talk about, with its value and where that came from.

    Provenance lets the agent tell "the default" from "you set it".
    """

    live = settings_mod.effective(conn, conversation=conversation)
    out = []
    for key, setting in settings_mod.registry().items():
        if group and setting.group != group:
            continue
        state = live.get(key, {})
        out.append({
            "key": key, "label": setting.label, "value": state.get("value"),
            "source": state.get("source", "default"), "kind": setting.kind,
            "choices": list(setting.choices), "unit": setting.unit,
            "group": setting.group,
            "changeable": key not in DENIED and not setting.read_only,
            "needs_approval_to_raise": key in SPEND_WIDENING | MODE_WIDENING,
        })
    return out


def plan_setting(conn: sqlite3.Connection, key: str, value,
                 *, conversation: str | None = None) -> Change:
    """Decide what a settings write would do. Changes nothing.

    Four outcomes: an unknown key, a value the lever will not take, a widening that needs a tap, an ordinary
    change.
    """

    if key in DENIED:
        return Change(key, verdict="refuse",
                      why=_DENIED_BECAUSE.get(key)
                      or f"{key} is not a lever a tool may move. It decides whether YOU "
                         f"get asked before an expensive call, and a check that can "
                         f"switch itself off is not a check.")
    try:
        setting = settings_mod.registry()[key]
    except KeyError:
        return Change(key, verdict="refuse",
                      why=f"there is no setting called {key!r}. `get_settings` lists them.")
    if setting.read_only:
        return Change(key, verdict="refuse",
                      why=f"{key} is read-only ({setting.read_only}).")
    try:
        coerced = setting.coerce(value)
    except Exception as exc:                                               # noqa: BLE001
        return Change(key, verdict="refuse", why=str(exc))

    was = settings_mod.get(conn, key, conversation=conversation)
    if coerced == was:
        return Change(key, coerced, was, verdict="refuse",
                      why=f"{key} is already {was!r} — nothing to change.")

    if key in SPEND_WIDENING and _is_wider(coerced, was):
        return Change(key, coerced, was, verdict="pause",
                      why=f"Raise {setting.label} from {was} to {coerced}? This lets a run "
                          f"spend more than it can now, which is the one change here that "
                          f"cannot be undone after the fact.")
    if key in MODE_WIDENING and presence_mod.setting_loosens(key, was, coerced):
        return Change(key, coerced, was, verdict="pause",
                      why=f"Widen {setting.label} from {was} to {coerced}? New chats would run more of your own calls without a card.")
    return Change(key, coerced, was, verdict="flow")


def _is_wider(new, old) -> bool:
    """Whether the new value permits more than the old one.

    Numbers only; a non-numeric value is treated as widening, the safe direction.
    """
    try:
        return float(new) > float(old)
    except (TypeError, ValueError):
        return True


def apply_setting(conn: sqlite3.Connection, change: Change, *,
                  conversation: str | None = None) -> str:
    """Write a change that has already been decided. Refuses anything not decided `flow`.

    `plan_setting` and this are separated by an approval and a resume; a caller that lost the verdict must not
    get a write for free.
    """

    if change.verdict == "refuse":
        raise ValueError(change.why)
    scope = settings_mod.CONVERSATION if conversation else settings_mod.GLOBAL
    # Committed here: `set_value` leaves the transaction to its caller, and this tool call's connection closes
    # when the endpoint returns, so without it the write is reported but never stored.
    with conn:
        settings_mod.set_value(conn, change.key, change.value, source=AGENT,
                               scope=scope, scope_id=conversation or "")
    return (f"{change.key} is now {change.value!r} (was {change.was!r}). "
            f"Recorded as changed by the assistant; you can see and undo it in Settings.")
