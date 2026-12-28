"""A tap the room cannot write.

**THE HOLE THIS CLOSES.** The cell mounts the state volume read-write, and
`core/agent/loop/replay.py`'s resume gate asks one question: is `decided_at` filled in? Nothing signed
the row and nothing cross-checked it, so one `UPDATE` from inside the untrusted half made the
next resume perform an action as though a human had tapped approve. `decided_by` did not help —
it is selected back out and rendered as the "by" column on the Approvals screen, so the process
that forges the row also writes the string you would check it against.

**WHY A MAC AND NOT AN UNMOUNT.** Taking `state` off the cell is the real fix and it belongs to
phase 4, which rebuilds the room and touches checkpointing, the resume and the scheduler
anyway. This closes the attack in the meantime: the key lives in `OPENASSIST_APPROVAL_KEY`,
minted by `deploy/mint-secrets.sh` into `console.env` and `sentinel.env` and **deliberately not
into `agent.env`** — the same console+sentinel pair `OPENASSIST_GATEWAY_ADMIN_TOKEN` already uses. A
room that can write every byte of that row still cannot produce the one field that makes it
count.

**WHAT IS BOUND, and why each field.** A version, so a tag minted before the content was bound
verifies nowhere; the approval id and the trace and span it belongs to, so a valid tag cannot be
lifted off one row and pasted onto another; the tool, so a decision about one action does not
authorise a different one; the decision itself, so `denied` cannot be promoted to `approved`;
`decided_at`, so a spent decision cannot be re-dated to look fresh; and the fingerprint of the
CONTENT the owner authorised — `amended_sha256` when they edited the call, else `input_sha256` —
so the genuine tuple cannot be paired with arguments the caller chose. The guard recomputes that
fingerprint from the live call and never reads it off the request.
A cloud-grant gate has no call arguments, so its content is the run's recorded route
(`route_binding.route_sha256`: ns, tier and route JSON), signed by `approval_decide.decide` and
verified where the key is held, so a DB writer who rewrites the route after the tap breaks the tag.

**THERE IS NO LEGACY SWITCH.** A tag of the older shape fails everywhere; the resumed call is
asked again (`core/agent/gate.asks_again`).

**IT IS NOT AN AUTHORISATION TOKEN.** It says this row was written by something holding the
door's key. It does not say a human looked at the card — nothing in software can say that. What
it removes is the room's ability to assert it.

**AND THE CHECK IN THE ROOM IS ADVISORY, WHICH IS WORTH SAYING PLAINLY.** `plan_resume`
runs in the agent's half: the console hands a resume across (`core/agent/loop/relay.py`,
`core/agent/subagents/legs.py`), the cell's `/resume` plans it (`core/cell/api.py`) and
`resume_run` plans again (`core/agent/loop/resume.py`), with no key in the agent's environment. So
a plan made there cannot verify the tag, and a row the agent forged is not refused at that
plan. Only a process that holds the key binds (the console's `openassist resume` and the tap
path). What the room
cannot skip is the sentinel: the gateway mounts `/audit`,
holds this same key, and refuses to spend an approval it cannot verify. So `matches()` binds
only where the key is: in a process WITHOUT it (the room, by design) a decided row passes
through, and the resumed call is re-presented to the guard, which recomputes the tag
(`gateway/internal/policy/decisionmac.go`). Refusing there instead left every real tap
unresumable, since the room can never hold the key.

**THE SCOPE IS SIGNED WHEN IT WIDENS.** A `run` decision ("Allow for this task") appends `run`
to the signed string.

The string is in lockstep with `gateway/internal/policy/decisionmac.go`, pinned by
`gateway/testdata/decision-mac.json` (`tests/contract/test_decision_mac_lockstep.py`).
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
from core.util import fingerprint
from core.security import route_binding
from core.security.audit import ROUTE_GATE_SPAN

__all__ = ["KEY_ENV", "SINGLE_PROCESS_ENV", "SCOPE_RUN", "SCOPE_MARK", "VERSION", "MissingKey", "key", "tag",
           "matches", "content_sha256", "preview_tag", "private_block", "required_here", "single_process",
           "startup_refusal", "UNTAPPED", "SHOWN", "vouches", "tapped", "decided_rows", "shown"]

KEY_ENV = "OPENASSIST_APPROVAL_KEY"

#: Set by a container that runs every half in ONE process: there is no room to defend against,
#: so it signs nothing and needs no key — the host lane's posture, inside a container. The
#: gateway reads the same name (`policy.SingleProcessEnv`).
SINGLE_PROCESS_ENV = "OPENASSIST_SINGLE_PROCESS"

#: The first field of every signed string. A tag without it is older than content binding.
VERSION = "v2"

#: `|` cannot appear in any bound field — the id is an integer, the timestamp is an integer,
#: the ids and the fingerprint are hex, the version is a constant, and the tool is a
#: registered name. Joining on a character a field could
#: contain would let two different rows render the same string to sign.
_SEP = "|"


class MissingKey(RuntimeError):
    """This deployment has a room and no key, so a decision here cannot be made to count."""


def key() -> bytes:
    return (os.environ.get(KEY_ENV) or "").strip().encode()


def required_here() -> bool:
    """Whether an unsigned decision is a refusal rather than a normal host install.

    **`in_container()`, AND NOT `cell_client.configured()`. A journey wall settled this.** The
    first version asked the cell URL, which is how the DOOR knows a room exists — and it is
    unset inside the room itself, so the verifier disarmed in the one process the forgery
    happens in. The wall wrote a forged row from the cell and watched `matches()` return true.
    Every service in the compose file carries the container marker, so this is the question
    that has the same answer on both sides of the wall.

    A host install has no untrusted half and pays nothing, and neither does a container that
    runs every half in one process (`SINGLE_PROCESS_ENV`).
    """
    from core.runtime import in_container

    return bool(in_container()) and not single_process()


def single_process() -> bool:
    return os.environ.get(SINGLE_PROCESS_ENV) == "1"


def startup_refusal() -> str | None:
    """The one sentence the door exits with when it would run keyless in a container, or None.

    **A DOOR WITHOUT THE KEY CANNOT SIGN A DECISION**, so every tap in a split deployment would
    raise `MissingKey` while the owner looks at the card — and the guard beside it verifies
    nothing when its own copy is gone. Refused at start rather than at the first tap. Not asked
    by the room (`core cell`), which never holds the key; the gateway asks its own copy
    (`policy.KeylessRefusal`).
    """
    if key() or not required_here():
        return None
    return (f"{KEY_ENV} is empty in this container, so no approval could be signed; run "
            f"`bash deploy/mint-secrets.sh` to write it into console.env, or set "
            f"{SINGLE_PROCESS_ENV}=1 if this container runs every half in one process.")


#: The one scope that widens a tap: the same call, or a fetch to the same host, may repeat for
#: the rest of the run. The guard spells it the same (`policy.ScopeRun`).
SCOPE_RUN = "run"
#: The scope of a tap on a private-data card: this call, and a grant on the one mark it named. Signed like `run`; the guard mints the grant
#: only from a tap that carries it, and the door gives it only to a private-data card (`policy.ScopeMark`).
SCOPE_MARK = "mark"
#: "Allow for this chat": the mode-controlled case (`chat`) or the command prefixes (`chat-prefix`) of the held call, under the chat's key until
#: Start clean. Signed like `run`; the guard works out what the grant is on from the call itself (`policy.ScopeChat`, `policy.ScopeChatPrefix`).
SCOPE_CHAT = "chat"
SCOPE_CHAT_PREFIX = "chat-prefix"
#: Every scope that widens a tap, and so is signed.
WIDENING = (SCOPE_RUN, SCOPE_MARK, SCOPE_CHAT, SCOPE_CHAT_PREFIX)


def tag(*, approval_id, trace_id, span_id, tool, decision, decided_at, content_sha256,
        scope: str | None = None) -> str | None:
    """The hex MAC for one decision, or `None` where no key is configured and none is needed.

    `content_sha256` is the fingerprint of what the decision authorised — the amended call's
    when the owner edited it, else the one they were shown. `""` where the pause carried no
    arguments because there is no call under the pause (a grant, a job start, a route); a call with no arguments has a
    fingerprint of its own (`core.util.fingerprint`), and the guard never spends a tap for a call without one.

    Raises `MissingKey` when a room exists and the key does not: writing an unsigned decision
    there would be a row the resume has to either refuse (breaking the product) or accept
    (reopening the hole), and neither belongs behind a silent `None`.
    """
    secret = key()
    if not secret:
        if required_here():
            raise MissingKey(
                f"this deployment has a room, so a decision has to be signed, and {KEY_ENV} is "
                f"not set in this process. `bash deploy/mint-secrets.sh` writes it into "
                f"console.env and sentinel.env.")
        return None
    parts = [VERSION, approval_id, trace_id or "", span_id or "", tool or "", decision,
             decided_at, content_sha256 or ""]
    if scope in WIDENING:
        parts.append(scope)
    message = _SEP.join(str(part) for part in parts)
    return hmac.new(secret, message.encode(), hashlib.sha256).hexdigest()


def content_sha256(row, arguments: dict | None = None) -> str:
    """The fingerprint of what `row` authorised, RECOMPUTED FROM THE CONTENT on record.

    The amended call (`amended_json`) when the owner edited it, else the arguments the gateway
    held the call with (`approval_previews.arguments`, which `replay.approval_for` joins in as
    `arguments`), else `arguments` — the call the caller is about to run. Never a stored sha: a
    row the room can write carries whatever sha the room likes. `""` when there is no content to
    fingerprint, which matches only a decision that bound none. The card a tap is made on is
    fingerprinted from the same sources (`core/security/approvals.shown_sha256`).
    """

    for source in (_get(row, "amended_json"), _get(row, "arguments")):
        if source:
            try:
                arguments = json.loads(source)
            except (TypeError, ValueError):
                return ""
            break
    if not isinstance(arguments, dict):
        return ""
    try:
        return fingerprint.input_sha256(str(_get(row, "tool") or ""), arguments,
                                        str(_get(row, "ns") or ""), str(_get(row, "cwd") or ""))
    except fingerprint.UnfingerprintableInput:
        return ""


def matches(row, *, expected: str | None = None, arguments: dict | None = None) -> bool:
    """Whether `row`'s stored tag is the one its own fields and its content imply.

    `row` is anything with the approval columns by name — a `sqlite3.Row` or a dict.
    `arguments` is the call about to run, the last source `content_sha256` falls back on.
    Compared with `hmac.compare_digest`, because a timing side channel on the one field the
    room is trying to guess is the whole point of using a MAC.
    """
    secret = key()
    stored = (_get(row, "decided_mac") or "") if expected is None else (expected or "")
    if not secret:
        # NOTHING TO VERIFY AGAINST, SO NOTHING IS DECIDED HERE. On a host install there is no
        # untrusted half; in the room the key is absent on purpose, and the guard that holds
        # it is where a forged row is refused. Passing the row through is what the module
        # docstring means by advisory.
        return True
    if not stored:
        return False
    if _get(row, "span_id") == ROUTE_GATE_SPAN:
        # A GATE'S CONTENT IS THE ROUTE the caller attached, never a recomputed call
        # fingerprint; a gate row that names none is refused rather than read as empty.
        content = _gate_content(row)
        if content is None:
            return False
    else:
        content = content_sha256(row, arguments)
    want = tag(approval_id=_get(row, "id"), trace_id=_get(row, "trace_id"),
               span_id=_get(row, "span_id"), tool=_get(row, "tool"),
               decision=_get(row, "decision"), decided_at=_get(row, "decided_at"),
               content_sha256=content, scope=_get(row, "scope"))
    return bool(want) and hmac.compare_digest(want, stored)


#: THE CLOSURES NOBODY TAPPED, each with the one decision and the one `decided_by` its writer
#: stamps — `None` where the writer names whoever asked (a stop names its stopper). The clock
#: (`approvals.expire_stale`) and a run moving past the card (`supersede.withdraw_superseded`)
#: write `expired` as `system`; a stop (`cancel.close_cards`) writes `denied`, and so does the
#: revoke of a standing grant (`standing_grants.record_revoke`, naming who revoked it). None of
#: them mints a tag, because none authorises anything, so the SHAPE is the whole check a reader
#: can make: a row claiming one of these vias with any other decision is not one of these.
UNTAPPED: dict[str, tuple[str, str | None]] = {
    "expired": ("expired", "system"),
    "withdrawn": ("expired", "system"),
    "stopped": ("denied", None),
    "revoked": ("denied", None),
}


def tapped(row) -> bool:
    """Whether this row is a decision the owner's tap made, for a reader that ACTS on one (`parks.sync` closes a park on it): `vouches`, and not a closure
    nobody tapped. An `UNTAPPED` row carries no tag by design, so its shape is all `vouches` can check, and a room can write that shape: a row with
    `decided_via='stopped'` and `decision='denied'` is one INSERT. It is fit to be drawn and never to close or settle anything. The owner's real stop and a
    removed task close a park through the sentinel (`parks.close_run`, `parks.close_task`), on their own routes, and need no row to be believed."""
    return _get(row, "decided_via") not in UNTAPPED and vouches(row)


def vouches(row) -> bool:
    """Whether this process can SHOW a decided row as the door's own account of a decision.

    For a surface that DRAWS a decision — the paused step a reload reads
    (`reads.trace.steps_of`), the `resumed` frame a live tab reads (`replay.latest_decision`) —
    never for one that SPENDS it: `matches` is that, and it passes a keyless row through because
    the guard binds downstream. Nothing binds downstream of a screen, so this does not.

      * A closure nobody tapped (`UNTAPPED`) carries no tag by design; it stands when its shape
        is the one its writer stamps, and in no other shape — so a row cannot claim
        `decided_via='expired'` and `decision='approved'` to slip past the tag.
      * Everything else — a tap (`single`, `bulk`) and a row with no via at all, which no writer
        stamps on a decided row any more — needs a tag this process verifies.
      * WHERE NO KEY IS HELD: a host install, or one process in a container, has no room to
        forge anything, so its rows stand. A keyless process in a split deployment is the room
        itself, and it vouches for nothing — it cannot tell its own forgery from a tap.

    THE CONTENT IS TRIED, NOT RECOMPUTED. The tag binds the fingerprint of what was authorised,
    and the door's tap took it from sources that may be gone by the time anyone reads the trace
    (the pending checkpoint moves on). Here the question is only whether the decision fields
    were signed by the key, so each fingerprint on record is a candidate — the stored
    `amended_sha256`/`input_sha256`, the one `content_sha256` recomputes, and none — and a
    room that writes any of them still cannot produce the tag over its own decision.
    """
    via = _get(row, "decided_via")
    if via in UNTAPPED:
        decision, by = UNTAPPED[via]
        return _get(row, "decision") == decision and (by is None or _get(row, "decided_by") == by)
    secret = key()
    if not secret:
        return not required_here()
    stored = str(_get(row, "decided_mac") or "")
    if not stored:
        return False
    tried: set[str] = set()
    if _get(row, "span_id") == ROUTE_GATE_SPAN:
        # A gate's tag covers the route and nothing else, as `matches` reads it: no fallback
        # to other fingerprints or to "", or a pre-route-binding tag shows verified here
        # while `plan_resume` refuses the same row.
        candidates = (_gate_content(row),)
    else:
        candidates = (_get(row, "amended_sha256"), _get(row, "input_sha256"),
                      content_sha256(row), "")
    for content in candidates:
        if content is None and _get(row, "span_id") == ROUTE_GATE_SPAN:
            return False
        content = str(content or "")
        if content in tried:
            continue
        tried.add(content)
        want = tag(approval_id=_get(row, "id"), trace_id=_get(row, "trace_id"),
                   span_id=_get(row, "span_id"), tool=_get(row, "tool"),
                   decision=_get(row, "decision"), decided_at=_get(row, "decided_at"),
                   content_sha256=content, scope=_get(row, "scope"))
        if want and hmac.compare_digest(want, stored):
            return True
    return False


def decided_rows(conn, trace_id: str) -> list[dict]:
    """Every DECIDED approval of `trace_id`, in id order, each with `verified` — `vouches`'s
    answer — beside the six fields a surface shows. `conn` is any sqlite3 connection with
    `row_factory = sqlite3.Row`; the columns the tag binds come back so the check needs no
    second read, and `arguments` is the held call (`approval_previews`) `content_sha256` reads.
    """
    rows = conn.execute(
        "SELECT a.id, a.trace_id, a.span_id, a.ns, a.cwd, a.tool, a.decision, a.decided_at, "
        "       a.decided_by, a.decided_via, a.scope, a.decided_mac, a.input_sha256, "
        "       a.amended_json, a.amended_sha256, p.arguments "
        "FROM approvals a LEFT JOIN approval_previews p "
        "  ON p.span_id = a.span_id AND p.trace_id = a.trace_id "
        "WHERE a.trace_id = ? AND a.decided_at IS NOT NULL ORDER BY a.id",
        (trace_id,)).fetchall()
    out = []
    for row in rows:
        full = dict(row)
        if full["span_id"] == ROUTE_GATE_SPAN:
            # Live from the run row, never a stored column: see `route_binding`.
            full["route_sha256"] = route_binding.route_sha256(conn, full["trace_id"])
        out.append({**full, "verified": vouches(full)})
    return out


#: WHAT A SURFACE SHOWS OF A DECISION, in this order: the six fields the paused step and the
#: `resumed` frame carry, and `decision_verified` — `vouches`'s answer — so a surface can
#: draw a row nothing verified as exactly that rather than as somebody's tap.
SHOWN = ("approval_id", "decision", "decided_at", "decided_by", "decided_via", "scope",
         "decision_verified")


def shown(row: dict) -> dict:
    """One `decided_rows` row as the `SHOWN` fields."""
    return {"approval_id": row["id"], "decision": row["decision"],
            "decided_at": row["decided_at"], "decided_by": row["decided_by"],
            "decided_via": row["decided_via"], "scope": row["scope"],
            "decision_verified": bool(row["verified"])}


#: The first field of the tag the guard mints over a card's text (`policy.PreviewMAC`).
PREVIEW_VERSION = "preview-v3"


def _canon(parts) -> str:
    """The hash of a list of strings, each preceded by its length as four big-endian bytes, so no value runs into the next and the result holds
    no `|`. `policy.canonHex` is the Go twin; `gateway/testdata/decision-mac.json` pins both."""
    digest = hashlib.sha256()
    for part in parts:
        raw = str(part).encode()
        digest.update(len(raw).to_bytes(4, "big"))
        digest.update(raw)
    return digest.hexdigest()


def private_block(private: dict | None) -> tuple[str, str, str]:
    """The three fields the tag carries after the fingerprint, from a private-data card's block (`{match, leaves, sources, host}`): the match
    with what leaves, what the session read, and where the call goes, each a hash or empty. Only the keys the guard writes are read, so a key
    a room adds to the stored JSON changes nothing here and nothing the card serves."""
    private = private if isinstance(private, dict) else {}
    match, leaves = private.get("match"), [str(x) for x in (private.get("leaves") or [])]
    sources, host = [str(x) for x in (private.get("sources") or [])], str(private.get("host") or "")
    held = ""
    if isinstance(match, dict) or leaves:
        fields = ["n", "", "", "", ""]
        if isinstance(match, dict):
            fields = ["m", *(str(match.get(k) or "") for k in ("class", "source", "would", "masked"))]
        held = _canon([*fields, *leaves])
    return held, _canon(sources) if sources else "", _canon([host]) if host else ""


def preview_tag(*, trace_id, span_id, tool, action, content_sha256, private: dict | None = None) -> str | None:
    """The tag the guard mints over the text a card shows, the fingerprint of the held call and, on a private-data card, its match, what leaves,
    what the session read and where the call goes, or None where no key is held. The door verifies it, it never mints one for a card: the text it
    binds is the guard's rendering. Pinned by `gateway/testdata/decision-mac.json` (`preview_cases`).

    **THE TRACE IS BOUND, as a hash of its own so no byte of it can run into the field beside it.** A call id repeats across runs and the room writes
    `approval_previews`, so a preview the guard tagged for one run, copied under another run's span, would verify there (and show on a decided row
    nobody tapped, which carries no tag of its own); under its own trace it verifies nowhere else."""
    secret = key()
    if not secret:
        return None
    message = _SEP.join([PREVIEW_VERSION, str(span_id or ""), str(tool or ""),
                         str(action or ""), str(content_sha256 or ""), *private_block(private), _canon([trace_id or ""])])
    return hmac.new(secret, message.encode(), hashlib.sha256).hexdigest()


def _gate_content(row) -> str | None:
    """The route digest a gate row carries, or None when it carries none (not the same as '')."""
    try:
        value = row["route_sha256"]
    except (KeyError, IndexError, TypeError):
        return None
    return None if value is None else str(value)


def _get(row, name: str):
    try:
        return row[name]
    except (KeyError, IndexError, TypeError):
        return getattr(row, name, None)
