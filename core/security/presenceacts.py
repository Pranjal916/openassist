"""What the password sheet says is being allowed (rt-31): the act and its object in plain words, built on the server from the very request it
refuses, never from the page's own description. Each object passes through the approval card's visibility rules (`visible_text`) and is cut
at `OBJECT_MAX`, so a name made to look like another, or a line break, reads as what it is. `account.require_presence(act=...)` carries
the sentence; a route that names no act falls back to its `presence.ROUTES` row."""

from __future__ import annotations

import json
import urllib.parse
from collections.abc import Iterable, Mapping

# THROUGH `approvals`, never `approval_card` directly: the two import each other and `approvals` is the one that loads them in order.
from core.rooms.domain.ticket import plugin_of
from core.security.approvals import host_field, visible_text
from core.security.cardframe import card_headline
from core.types import plugin_title

__all__ = ["OBJECT_MAX", "shown", "use_model", "folder", "tool_allow", "tool_on", "task_on", "spend", "setting", "provider", "card", "setting_writes", "chat_mode", "listed", "address", "use_models", "folders", "call", "of_card",
           "skill_on", "learned_skill", "setting_default", "overrides", "RUNTIME_WORDS"]

#: The longest object a sentence draws; a longer one is cut with an ellipsis.
OBJECT_MAX = 80


def shown(value: object) -> str:
    """An object as the sheet may draw it: escaped as an approval card escapes it (a line break and a tab too, since it is one line), and cut."""
    text = visible_text(str(value))[0].replace("\n", "\\n").replace("\t", "\\t")
    return text if len(text) <= OBJECT_MAX else text[:OBJECT_MAX - 1] + "…"


#: How many objects a sentence names before it says "and N more".
LISTED_MAX = 3


def listed(objects: list[str]) -> str:
    """Objects already shown, in one phrase: "A", "A and B", "A, B and C"; more than `LISTED_MAX` are "A, B and N more"."""
    if len(objects) > LISTED_MAX:
        return f"{', '.join(objects[:LISTED_MAX - 1])} and {len(objects) - LISTED_MAX + 1} more"
    return objects[0] if len(objects) == 1 else f"{', '.join(objects[:-1])} and {objects[-1]}"


def address(url: str) -> str:
    """A URL as the sheet may draw it: its host whole and spelled out as an approval card spells it (`host_field`), a host too long to
    draw kept by its END, where the domain that owns it is, and then as much of the rest as fits. Never cut so the host's start shows alone."""
    parts = urllib.parse.urlsplit(str(url))
    if not parts.netloc:
        return shown(url)
    lead = f"{parts.scheme}://" if parts.scheme else "//"
    host = host_field(lead + parts.netloc)[0][len(lead):].replace("\n", "").replace("\t", "")
    if len(host) > OBJECT_MAX:
        return "…" + host[-(OBJECT_MAX - 1):]
    rest = shown(urllib.parse.urlunsplit(("", "", parts.path, parts.query, parts.fragment)))
    room = OBJECT_MAX - len(lead) - len(host)
    return lead + host + (rest if len(rest) <= room else rest[:max(room - 1, 0)] + "…")


def _member(member: str) -> str:
    slug, model = member.split("/", 1) if "/" in member else ("", member)
    return f"{shown(model)} on {shown(slug)}" if slug else shown(model)


def use_model(member: str) -> str:
    return use_models([member], first=True)


def use_models(members: list[str], *, first: bool) -> str:
    """Models added to the chat chain, each with the provider it sends to. `first`: one model, now the one that answers."""
    if first and len(members) == 1:
        return f"Use {_member(members[0])} as your chat model"
    return f"Let your chats use {listed([_member(m) for m in members])}"


def folder(plugin: str, path: str, *, writes: bool | None) -> str:
    """`writes` None: the request names no mode, so the plugin's declared one applies and the sentence claims neither."""
    title = shown(plugin_title(plugin))
    if writes is None:
        return f"Give {title} the folder {shown(path)}"
    return f"Let {title} change files in {shown(path)}" if writes else f"Add the folder {shown(path)} for {title}, read-only"


def folders(plugin: str, given: list[tuple[str, bool]]) -> str:
    """Several folders a save adds or widens, each with its access: `(path, read-write)`."""
    if len(given) == 1:
        return folder(plugin, given[0][0], writes=given[0][1])
    each = [f"{shown(path)} ({'can change files' if writes else 'read-only'})" for path, writes in given]
    return f"Give {shown(plugin_title(plugin))} {listed(each)}"


def tool_allow(plugin: str, tool: str) -> str:
    return f"Set {shown(tool)} of {shown(plugin_title(plugin))} to Always allow"


def tool_on(plugin: str, tool: str | None = None) -> str:
    return f"Turn {shown(tool)} of {shown(plugin_title(plugin))} back on" if tool else f"Turn {shown(plugin_title(plugin))}'s tools back on"


def task_on(name: str) -> str:
    return f"Turn on the task {shown(name)}"


def skill_on(name: str) -> str:
    return f"Switch on the skill {shown(name)}"


def learned_skill(title: str) -> str:
    return f"Add the learned skill {shown(title)}, switched on"


def setting_default(key: str, label: str, default: object) -> str:
    """Dropping an override whose default is looser: the setting it puts back, and to what (the sheet said "Loosen a setting: <key>")."""
    value = f"${_money(default)}" if key == "caps.metered_budget_usd_per_day" else shown(_word(default, key))
    return f"Put {shown(label)} back to its default, {value}"


#: The runtimes as Settings › Advanced names them (`RUNTIMES` in frontend/src/surfaces/settings/PluginAdvanced.tsx), not by the engine's keys: the sheet
#: said "run Widgets in the runsc runtime" beside a page that says "Stronger isolation".
RUNTIME_WORDS = {"runc": "Standard", "runsc": "Stronger isolation", "kata": "Strongest isolation"}

#: A setting's value as the page that sets it names it: the chat modes are the composer's Ask, Plan and Act, not `act`.
_VALUE_WORDS = {"chat.mode": {"manual": "Manual", "accept_edits": "Accept edits", "plan": "Plan", "auto": "Auto"}}


def overrides(plugin: str, given: Mapping[str, object]) -> str:
    """Settings › Advanced's overrides for one plugin (`tier_override`, `runtime`; None takes one away), each named with the value it sets."""
    title = shown(plugin_title(plugin))
    said = []
    if "tier_override" in given:
        tier = given["tier_override"]
        said.append(f"hold {title} to the {shown(tier)} safety level" if tier else f"put the safety level of {title} back to its own")
    if "runtime" in given:
        runtime = given["runtime"]
        if not runtime:
            said.append(f"put the runtime of {title} back to the one it was accepted under")
        elif str(runtime) in RUNTIME_WORDS:
            said.append(f"set the isolation of {title} to {RUNTIME_WORDS[str(runtime)]}")
        else:
            said.append(f"run {title} in the {shown(runtime)} runtime")
    text = " and ".join(said) or f"change the safety level of {title}"
    return text[:1].upper() + text[1:]


def spend(before: object, after: object) -> str:
    return f"Raise the daily spending limit from ${_money(before)} to ${_money(after)}"


def provider(slug: str, base_url: str | None) -> str:
    return f"Send your words to {address(base_url)} ({shown(slug)})" if base_url else f"Store a key for the model provider {shown(slug)}"


def setting(key: str, label: str, before: object, after: object) -> str:
    """One loosening setting write, in words."""
    if key == "models.chain":
        now = [str(m) for m in (after if isinstance(after, list) else [after])]
        new = [m for m in now if m not in (before if isinstance(before, list) else [before])] or now
        return use_models(new, first=bool(now) and new[0] == now[0] and len(new) == 1)
    if key == "caps.metered_budget_usd_per_day":
        return spend(before, after)
    if key == "ntfy.topic":
        return f"Send alerts to the topic {shown(after)}"
    return f"Change {shown(label)} to {shown(_word(after, key))}"


def chat_mode(after: object) -> str:
    """One chat's mode widened (`PATCH /sessions/{id}`), named as the composer's Mode control names it."""
    return f"Change this chat's mode to {shown(_word(after, 'chat.mode'))}"


def setting_writes(rows: Iterable[tuple[str, str, object, object]]) -> str:
    """Several loosening settings in one write: each named, in one sentence."""
    return "; ".join(setting(*row) for row in rows)


def card(headline: str | None, tool: str | None) -> str:
    """An approval card's allow: the card's own first line when it has one (an install, a task, an endpoint), else its tool. A row the gateway or
    the door puts above a card's words ("[CONTINUES BELOW…", a cut line: `cardframe`) is the box's and never the act, and a task's first line ends at
    its question, so the sheet names the card as its own first line does."""
    first = card_headline(headline or "")
    if first.strip():
        return shown((first.split("? ", 1)[0] + "?" if "? " in first else first).replace("`", ""))
    return f"Allow {shown(tool)}" if tool else "Allow the card you tapped"


#: The arguments a held call's object is read from, in order: what it runs, then where it writes, then where it goes.
_OBJECT_KEYS = ("command", "path", "file_path", "notebook_path", "to_path", "destination", "url")


def call(tool: str, arguments: Mapping[str, object], scope: str) -> str:
    """A held call's allow by the scope tapped, naming the tool, its plugin and the one thing it acts on: "Allow bash once to run rm -rf build",
    "Set write_file of Filesystem to Always allow, and allow it now on /mnt/docs/a.txt". The object is the call's own argument, shown."""
    plugin = plugin_of(tool)
    bare = tool.split("__", 2)[2] if plugin else tool
    name = f"{shown(bare)} of {shown(plugin_title(plugin))}" if plugin else shown(tool)
    key = next((k for k in _OBJECT_KEYS if isinstance(arguments.get(k), str) and str(arguments[k]).strip()), "")
    value = str(arguments.get(key) or "")
    what = "" if not key else f" to run {shown(value)}" if key == "command" else f" on {address(value) if key == 'url' else shown(value)}"
    if scope == "always" and plugin:
        return f"{tool_allow(plugin, bare)}, and allow it now{what}"
    return f"Allow {name} {'once' if scope == 'once' else 'for this task'}{what}"


def of_card(preview: Mapping[str, object] | None, tool: str | None, scope: str, digest: str | None = None) -> str:
    """What a card's password field says it allows, from the card as served (`approval_card.card_view`'s preview): a card that acts on approval by
    its headline (`card`), a held call by `call`. The decide route's refusal names the same sentence (`core/api/v1/approvals.py`)."""
    preview = preview or {}
    if preview.get("kind") == "grant" or not tool:
        return card(str(preview.get("action") or "") or None, tool)
    try:
        arguments = json.loads(str(preview.get("arguments") or ""))
    except ValueError:
        arguments = None
    if not isinstance(arguments, dict):
        shell = tool in ("bash", "Bash") and str(preview.get("action") or digest or "").strip()
        arguments = {"command": shell} if shell else {}
    return call(tool, arguments, scope)


def _money(value: object) -> str:
    try:
        return f"{float(value):.2f}"                                    # type: ignore[arg-type]
    except (TypeError, ValueError):
        return shown(value)


def _word(value: object, key: str = "") -> str:
    if isinstance(value, (list, tuple)):
        return ", ".join(map(str, value))
    return _VALUE_WORDS.get(key, {}).get(str(value), str(value))
