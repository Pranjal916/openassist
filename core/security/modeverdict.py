"""The sentinel's own verdict on a held call, as the card records it (rt-31).

THE RULE COLUMN IS THE ROOM'S WORD. The cell mounts the state database read-write and the decision MAC does not bind the rule, so a card's
`rule` says nothing the room could not have rewritten: on a card that holds a call, one tap rests on the sentinel's verdict, never on the
column. An Ask or Plan chat's card (`MODE:ask`, `MODE:plan`) is filed BEFORE the sentinel decides the call, so for it the rule says nothing at
all. THE CONSOLE asks the sentinel what it WOULD decide of the call on record
(`POST /verdict`, the standing bearer, a route the agent and the rooms are not granted; it spends, files and records nothing) the first time it
serves or decides any card that holds a call (`ask_if_missing`; `holds_call`), and keeps the answer on the row (`approvals.sentinel_verdict`):
`{decision, rule, irreversible, mac}`. A morning card's word is its park file instead (`parked_ordinary`), which the room cannot write. The
call it asks about is the pause's own checkpoint, else the arguments the guard spooled with it (a harness's card), and only when that call's
fingerprint is the row's. The guard signs the answer with the
approval key the room does not hold (`gateway/internal/policy/verdict.go`, `VerdictMAC`), over the fingerprint it recomputes and the trace and
span, so a room that writes the row cannot turn `rm -rf` into an ordinary call; the strings are pinned by `gateway/testdata/decision-mac.json`
(`verdict_cases`) and the whole path by `gateway/testdata/verdict-vectors.json`.

`ordinary(row)` is the one reading `core.security.presence` takes: True only for a verdict that parses, verifies where a key is held, is not
irreversible, and is a call the same card in Act would take with one tap: for a write tool (`MAY_NOT_UNDO` less the shells) only an ALLOW; for a
shell (`SHELLS`) an allow or a pause under a one-tap rule other than a write outside the granted folders, since the signed `irreversible: false`
is the sentinel's word that its patterns hold nothing on the line destructive or unreadable; for the loop's own `bash` in the
runner (`RUNNER_SHELL`, on any sandbox driver but `host`: no network, no folder of the owner's, no bearer) also a write it could not place
(`effect-not-understood`) or one outside the granted folders, which can only land in the runner's scratch, and a line held as irreversible ONLY
for code the sentinel cannot read (the signed `unread`: `python3 -m pip --version`, `python3 analysis.py`), whose code can reach nothing but
that scratch, as `pytest -q` already runs there with no card. A line held for what it would do (`rm`, `git push`, an edit in place) is never
ordinary. For a plugin tool an allow or a pause under
`presence.PLUGIN_ONE_TAP_RULES` (its Ask hold among them, never a send to an address from outside); for any other tool an allow or a pause
under a one-tap rule. A missing, unreadable or unverified verdict is not ordinary (fails closed: the card asks for the password). A morning
card's park carries no irreversible flag, so a parked shell call is never ordinary.

WHAT THE ONE TAP RESTS ON: the sentinel's reading of the call. The shell is read by patterns, so a destructive line they miss is ordinary (and
runs with no card at all in Act), and a write is judged by where it lands (inside a granted folder and not in a brain), not by whether it
replaces a file.
"""

from __future__ import annotations

import hashlib
import hmac
import contextlib
import json
import sqlite3
import threading

from core.rooms.domain.ticket import plugin_of
from core.runs.replay_rows import last_checkpoint
from core.sandbox import registry
from core.security import cardlines, decision_mac, gateway_client
from core.security import previews as previews_mod
from core.security.audit import ROUTE_GATE_SPAN
from core.util import fingerprint as fingerprint_mod

__all__ = ["NO_CALL_TOOLS", "RUNNER_QUESTION", "RUNNER_SHELL", "SHELLS", "VERSION", "ask_if_missing", "encode", "holds_call", "ordinary", "parked_ordinary", "tag",
           "trusted"]

#: The first field of the signed string (`policy.verdictTagVersion`).
VERSION = "verdict-v1"

#: Every spelling of a shell: `presence.SHELLS`, in lockstep (`tests/api/test_account.py`; imported, it would be a cycle through `approvals`).
SHELLS = frozenset({"Bash", "bash", "sh", "shell", "run_command", "execute_command"})
_SHELLS_ANY_CASE = frozenset(name.lower() for name in SHELLS)
#: The loop's own shell, which runs in the runner (`core.agent.bash`): no network and no folder of the owner's, so a write the sentinel could
#: not place lands in that box's scratch. A harness's spelling (`Bash`) may run on a host, so for it such a write is not ordinary, and neither
#: is the loop's own under the `host` driver (`make serve`), where `bash` runs in this process (`_in_runner`).
RUNNER_SHELL = "bash"

#: The boot id `/verdict` is asked with for a line the runner runs (`_in_runner`). The sentinel reads a mode's case only for a line bound
#: for the runner (`policy.inRunner`: a non-empty boot id); the resume carries the real one (`core.agent.gate`). `/verdict` mints no
#: ticket, so this names no runner, only that the line is one; without it no card would offer "Allow for this chat".
RUNNER_QUESTION = "verdict-question"

#: The pauses a shell's card may be one tap under only where the line runs in the runner: a write the sentinel could not place, or one outside
#: the granted folders. Manual's ask (`manual-asks`) is filed only there. On a host either can land in the owner's own files (`cd ~ && echo x >> .zshrc`, `echo x >> ~/.ssh/authorized_keys`).
_RUNNER_PAUSES = frozenset({"effect-not-understood", "path-outside-namespace-needs-grant", "manual-asks"})

#: The hold of a line the sentinel cannot read whole (`irreversible-needs-approval` with the signed `unread`), one tap only in the runner.
_UNREAD_HOLD = "irreversible-needs-approval"

#: The built-in tools whose call may be one that cannot be taken back: `presence.BUILTIN_UNSURE`, in lockstep (`tests/api/test_account.py`;
#: imported, it would be a cycle through `approvals`). A mode's card for a write tool is one tap only on the sentinel's allow.
MAY_NOT_UNDO = frozenset({"Write", "Edit", "NotebookEdit", "WebFetch", "write_file", "memory_edit_head", "delete_note", "move_note"}) | SHELLS
_MAY_NOT_UNDO_ANY_CASE = frozenset(name.lower() for name in MAY_NOT_UNDO)

#: The pauses the sentinel would make that are ordinary on a mode's card: a read, send or write asked about because of where its words
#: came from or where it goes. In lockstep with `presence.ONE_TAP_RULES` minus the console's own rules (`tests/api/test_account.py`).
_ORDINARY_PAUSES = frozenset({
    "egress-unlisted-asks", "fetch-url-not-issued", "outbound-string-asks", "tainted-turn-asks",
    "path-outside-namespace-needs-grant", "egress-not-allowlisted", "egress-content-to-fetch-only-host",
})

#: The pauses that are ordinary on a PLUGIN tool's mode card: `presence.PLUGIN_ONE_TAP_RULES`, in lockstep (`tests/api/test_presence_facts.py`).
#: The hold the tool's Ask position raises is one of them (`irreversible-needs-approval`, which for a plugin tool means "set to Ask"; the
#: verdict's own `irreversible` stays false for it, since no plugin tool is on `irreversible_tools`); a send to an address from outside is not.
_PLUGIN_PAUSES = frozenset({
    "irreversible-needs-approval", "egress-unlisted-asks", "fetch-url-not-issued", "outbound-string-asks", "tainted-turn-asks",
    "egress-not-allowlisted", "egress-content-to-fetch-only-host",
})


def _plugin(tool: str) -> bool:
    """A plugin tool exactly when `presence` calls it one (`approval_kind.kind_of` reads `plugin_of`): `mcp__x` is neither."""
    return plugin_of(tool) is not None


def tag(*, trace_id: str, span_id: str, tool: str, content_sha256: str, decision: str, rule: str, irreversible: bool,
        unread: bool = False, chat_class: str = "", chat_prefixes: tuple[str, ...] | list[str] = ()) -> str | None:
    """The guard's tag over a verdict, or None where no key is held. The door verifies it and never mints one for a card it did not ask.
    The irreversible field is `u` for a line held only for code the sentinel cannot read (`policy.VerdictMAC`), so a room that writes the row
    cannot turn an `rm -rf` hold into one. A verdict that offers a chat grant (`chat_offer`) carries one more field, its class and prefixes
    hashed together, so the room cannot relabel "Allow for this chat"; one that offers none is signed without it."""
    secret = decision_mac.key()
    if not secret:
        return None
    flag = ("u" if unread else "1") if irreversible else "0"
    fields = [VERSION, str(span_id or ""), str(tool or ""), str(content_sha256 or ""), str(decision or ""), str(rule or ""), flag,
              decision_mac._canon([trace_id or ""])]
    if chat_class or chat_prefixes:
        fields.append(decision_mac._canon([chat_class or "", *chat_prefixes]))
    message = "|".join(fields)
    return hmac.new(secret, message.encode(), hashlib.sha256).hexdigest()


def encode(answer: dict | None) -> str | None:
    """The column's text for the sentinel's answer, or None when there was no answer to keep. `unread` (a shell line held only for code the
    sentinel cannot read) is kept for the card's words and for `ordinary`, which counts it only where it verifies under the tag."""
    if not isinstance(answer, dict) or not isinstance(answer.get("irreversible"), bool) or not answer.get("decision"):
        return None
    return json.dumps({"decision": str(answer["decision"]), "rule": str(answer.get("rule") or ""),
                       "irreversible": answer["irreversible"], "mac": str(answer.get("mac") or ""),
                       **({"unread": True} if answer.get("unread") is True else {}),
                       **({"chat_class": answer["chat_class"]} if isinstance(answer.get("chat_class"), str) and answer["chat_class"] else {}),
                       **({"chat_prefixes": [p for p in answer["chat_prefixes"] if isinstance(p, str)]}
                          if isinstance(answer.get("chat_prefixes"), list) and answer["chat_prefixes"] else {})}, sort_keys=True)


def _verifies(row, verdict: dict) -> bool:
    """Does the verdict's tag verify over the row's call (or, with no key here, is none required)? The room writes the column, so only this
    says the sentinel gave the answer."""
    unread = verdict.get("irreversible") is True and verdict.get("unread") is True
    kase, prefixes = verdict.get("chat_class"), verdict.get("chat_prefixes")
    if not isinstance(kase, str | None) or not (prefixes is None or isinstance(prefixes, list) and all(isinstance(p, str) for p in prefixes)):
        return False
    want = tag(trace_id=str(_field(row, "trace_id") or ""), span_id=str(_field(row, "span_id") or ""), tool=str(_field(row, "tool") or ""),
               content_sha256=str(_field(row, "input_sha256") or ""), decision=str(verdict.get("decision") or ""),
               rule=str(verdict.get("rule") or ""), irreversible=verdict.get("irreversible") is True, unread=unread,
               chat_class=kase or "", chat_prefixes=prefixes or ())
    if want is None:
        return not decision_mac.required_here()
    return hmac.compare_digest(want, str(verdict.get("mac") or ""))


def trusted(row, stored: str | None = None) -> str | None:
    """The row's kept verdict (or `stored`, read for it) when it parses and its tag verifies, else None: a verdict the room forged gives
    a card no words, no risk and no recommendation, and the card reads as one with no verdict."""
    text = stored if stored is not None else _field(row, "sentinel_verdict")
    try:
        verdict = json.loads(text or "")
    except (TypeError, ValueError):
        return None
    return text if isinstance(verdict, dict) and _verifies(row, verdict) else None


def recommendation(row) -> dict:
    """The card's third line, the Guard's word: `{text, source}`. The Guard is the sentinel, a separate process with fixed rules, and its verdict
    on this call is signed (`tag`); one that does not verify draws `unverified`, and so does a card with none. `low risk` is `ordinary`."""
    try:
        verdict = json.loads(_field(row, "sentinel_verdict") or "")
    except (TypeError, ValueError):
        verdict = None
    if not isinstance(verdict, dict):
        return {"text": "no verdict", "source": "unverified"}
    unread = verdict.get("irreversible") is True and verdict.get("unread") is True
    if not _verifies(row, verdict):
        return {"text": "verdict did not verify", "source": "unverified"}
    if ordinary(row):
        return {"text": "low risk", "source": "guard"}
    if verdict.get("irreversible") is True and not unread:
        return {"text": "can't be undone", "source": "guard"}
    return {"text": "check it", "source": "guard"}


#: The cases a chat grant may be on, with the words "Allow … in this chat" uses (`cardlines.CHAT_WORDS`).
CHAT_CLASSES = cardlines.CHAT_WORDS


def chat_offer(row, verdict: str | None) -> dict | None:
    """What "Allow for this chat" on this card would write, from the sentinel's answer: `{class, words, prefixes}`, or None. ONLY WHEN THE
    VERDICT'S TAG VERIFIES over the row's call (`_verifies`): the class and prefixes are under it, so a room that writes the row cannot
    put words on the button the sentinel never said. The grant itself the sentinel works out again from the call at the spend
    (`policy/classgrants.go`)."""
    try:
        answer = json.loads(verdict or "")
    except (TypeError, ValueError):
        return None
    kase = answer.get("chat_class") if isinstance(answer, dict) else None
    if kase not in CHAT_CLASSES or not _verifies(row, answer):
        return None
    prefixes = list(answer.get("chat_prefixes") or ())
    return {"class": kase, "words": CHAT_CLASSES[kase], "prefixes": prefixes}


def _field(row, name: str):
    try:
        return row[name]
    except (KeyError, IndexError, TypeError):
        return None


def _in_runner(tool: str) -> bool:
    """Does this shell's line run in the runner? Only the loop's own `bash`, and only on a driver that sends it there: under `host`, or a
    driver that cannot be read, it runs on this machine."""
    if tool != RUNNER_SHELL:
        return False
    try:
        return registry.runner_expected()
    except registry.SandboxConfigError:
        return False


def _ordinary_answer(tool: str, decision: str, rule: str, *, read_whole: bool = False) -> bool:
    """Is this answer of the sentinel's about this tool one the same card in Act would take with one tap? See the module. `read_whole` is the
    verified `irreversible: false`: a shell's pause is ordinary only on it."""
    if decision == "allow":
        return True
    if decision != "need_approval":
        return False
    if tool.lower() in _SHELLS_ANY_CASE:
        if rule in _RUNNER_PAUSES:
            return read_whole and _in_runner(tool)
        return read_whole and rule in _ORDINARY_PAUSES
    pauses = _PLUGIN_PAUSES if _plugin(tool) else _ORDINARY_PAUSES
    return tool.lower() not in _MAY_NOT_UNDO_ANY_CASE and rule in pauses


#: The tool column of the console's own cards (`core.security.audit`: a task's run, an install, an endpoint, the cloud ask), filed at
#: `ROUTE_GATE_SPAN`: names no gateway or loop tool has (`tests/api/test_presence_facts.py`). NOT THE SPAN ALONE: the room writes the resumed
#: call's span as it writes the row, while the sentinel spends a tap only on the tool the decision MAC names, so a row rewritten to one of these
#: tools can never be spent on a held call.
NO_CALL_TOOLS = frozenset({"task", "cloud", "plugin", "providers"})


def holds_call(row) -> bool:
    """Does this card hold a call the sentinel paused? Every card does but the console's own (`NO_CALL_TOOLS` at `ROUTE_GATE_SPAN`)."""
    return not (str(_field(row, "span_id") or "") == ROUTE_GATE_SPAN and str(_field(row, "tool") or "") in NO_CALL_TOOLS)


def parked_ordinary(park) -> bool:
    """`ordinary` for a morning card: the sentinel's own rule from the park file (`core.util.parkfiles.Park`), which the room cannot write. A
    parked call is one the sentinel paused, never allowed."""
    return _ordinary_answer(str(park.tool or ""), "need_approval", str(park.rule or ""))


def ordinary(row) -> bool:
    """Does the sentinel's recorded, verified verdict make this card's call an ordinary one? See the module."""
    try:
        verdict = json.loads(_field(row, "sentinel_verdict") or "")
    except (TypeError, ValueError):
        return False
    if not isinstance(verdict, dict):
        return False
    decision, rule, tool = str(verdict.get("decision") or ""), str(verdict.get("rule") or ""), str(_field(row, "tool") or "")
    # A LINE HELD ONLY FOR CODE THE SENTINEL CANNOT READ, in the runner: the signed `unread` (under the tag below), never a line held for
    # what it would do.
    unread = verdict.get("irreversible") is True and verdict.get("unread") is True
    if unread:
        if not (_in_runner(tool) and decision == "need_approval" and rule == _UNREAD_HOLD):
            return False
    elif verdict.get("irreversible") is not False or not _ordinary_answer(tool, decision, rule, read_whole=True):
        return False
    # NO KEY HERE counts only where no room can forge the row (a host install); a container that should hold one does not count it.
    return _verifies(row, verdict)


#: The sentinel's answers this process has had, by (trace, span, tool, fingerprint), so the queue does not ask `/verdict` again for every
#: held card on every load. Only the real sentinel's signed answers; bounded, oldest out first.
_ASKED: dict[tuple[str, str, str, str], str] = {}
_ASKED_MAX = 1024


_ASKED_LOCK = threading.Lock()


def _remember(key: tuple[str, str, str, str], stored: str) -> None:
    with _ASKED_LOCK:
        _ASKED.pop(key, None)
        _ASKED[key] = stored
        while len(_ASKED) > _ASKED_MAX:
            _ASKED.pop(next(iter(_ASKED)))


def _call_on_record(conn: sqlite3.Connection, row, trace: str, span: str, tool: str) -> tuple[dict, str, str] | None:
    """The held call the card is about, as (arguments, ns, cwd): the loop's pause checkpoint, else the arguments the guard spooled with the
    held call (`approval_previews`; a harness's card has no checkpoint). THE CALL ON RECORD, ONLY IF IT IS THE CARD'S: one whose
    fingerprint is not the row's is asked about by nobody."""
    want = str(_field(row, "input_sha256") or "")
    held = last_checkpoint(conn, trace, "pending_approval") if trace else None
    if isinstance(held, dict) and not held.get("done") and held.get("span_id") == span and held.get("tool") == tool:
        arguments, ns, cwd = held.get("arguments") or {}, str(held.get("ns") or _field(row, "ns") or ""), str(held.get("cwd") or "")
        if fingerprint_mod.input_sha256(tool, arguments, ns, cwd) == want:
            return arguments, ns, cwd
    stored = previews_mod.preview_for(conn, span, trace) if trace and span else None
    try:
        spooled = json.loads(str(stored.get("arguments") or "")) if stored else None
    except ValueError:
        return None
    ns, cwd = str(_field(row, "ns") or ""), str(_field(row, "cwd") or "")
    if isinstance(spooled, dict) and fingerprint_mod.input_sha256(tool, spooled, ns, cwd) == want:
        return spooled, ns, cwd
    return None


def ask_if_missing(conn: sqlite3.Connection, row, *, ask=None) -> str | None:
    """The row's verdict, asked of the sentinel and stored when a pending card that holds a call (`holds_call`) has none yet, whatever its
    rule column says (the room writes that). `ask` is `gateway_client.verdict`. The answer's `held` becomes the card's preview
    (`previews.show_held`), so a mode's card reads as the same call's card in Act. Never raises: no answer stores nothing, and the card asks
    for the password. A kept verdict counts only when it verifies (`trusted`); otherwise it is asked again and replaced."""
    written = _field(row, "sentinel_verdict")
    have = trusted(row)
    tool = str(_field(row, "tool") or "")
    if have or not holds_call(row) or not tool or _field(row, "decided_at"):
        return have
    trace, span = str(_field(row, "trace_id") or ""), str(_field(row, "span_id") or "")
    try:
        call = _call_on_record(conn, row, trace, span, tool)
        if call is None:
            return None
        arguments, ns, cwd = call
        key = (trace, span, tool, str(_field(row, "input_sha256") or ""))
        stored = _ASKED.get(key) if ask is None else None
        held = None
        if stored is None:
            answer = (ask or gateway_client.verdict)(trace_id=trace, span_id=span, ns=ns, tool=tool, tool_input=arguments, cwd=cwd,
                                                     runner_boot=RUNNER_QUESTION if _in_runner(tool) else "")
            if not isinstance(answer, dict) or answer.get("fingerprint") != _field(row, "input_sha256"):
                return None
            stored = encode(answer)
            held = answer.get("held") if isinstance(answer.get("held"), dict) else None
            if stored is not None and ask is None:
                _remember(key, stored)
        # THE CARD IS THE GATEWAY'S, as the same call's card in Act is (gate 4, defect 6): the record a hold spools, its tag checked by the door.
        previews_mod.show_held(conn, span_id=span, trace_id=trace, held=held)
    except (sqlite3.Error, fingerprint_mod.UnfingerprintableInput, OSError, ValueError, TypeError):
        return None
    if stored is not None:
        # KEPT WHERE THE CONNECTION CAN WRITE (a read-only one, the queue's on some doors, asks again next time); the answer counts either way.
        with contextlib.suppress(sqlite3.Error), conn:
            conn.execute("UPDATE approvals SET sentinel_verdict = ? WHERE trace_id = ? AND span_id = ? AND decided_at IS NULL "
                         "AND (sentinel_verdict IS NULL OR sentinel_verdict = ?)", (stored, trace, span, written))
    return stored
