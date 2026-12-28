"""Minting, ending and checking the gateway's per-turn capability.

Doctrine rule 3: the sentinel mints a capability per trace rather than handing every
caller the same standing bearer. This is the one place that asks the gateway for one, ends
one, or asks whether one is still live; `core.security.capability` is where the CURRENT one
is carried once this module has it.

OWN DECODE, SHARED SOCKET. `/turns/*` is not `/authorize`'s shape — it carries no tool call
and no decision, and a failure to ask is `{}` here rather than a denial — so `post_status`
reads the answer for itself, over `gateway_client._call`, the one round trip to the
sentinel. Every body is a class of `core.security.sentinel_wire`.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import re
import time

from core.security import capability as capability_mod
from core.security import gateway_client
from core.security import posture as posture_mod
from core.security import sentinel_wire as wire
from core.security.rails import PolicyKeyError

logger = logging.getLogger(__name__)

__all__ = ["begin_turn", "begin_perform", "PerformRefused", "Capability", "end_turn", "check_turn", "child_turn", "child_turn_answer", "answered",
           "answer_strings", "read_posted", "read_chunks", "answer_text", "only_looks", "READ_SOURCES", "NOT_RECORDED",
           "enter_for_launch", "stop_if_refused", "LaunchRefused", "MintRefused", "MintUnavailable",
           "who_holds_turn", "GuardUnreachable", "how_a_turn_broke", "owner_urls", "short_id", "say", "recalled"]


class LaunchRefused(RuntimeError):
    """A launch that names a parent holds no capability, so it does not run."""


class MintRefused(RuntimeError):
    """A turn's own `/turns/begin` did not mint, and this process holds the standing bearer,
    so the turn does not run: it would present that bearer, the trusted door's key."""


class MintUnavailable(MintRefused):
    """The sentinel could not be asked at all (down, not yet listening, timed out), as opposed to answering with a refusal. Nothing ran, so asking again is safe: the
    scheduler retries a run that stopped on this a few times with short waits (`core.jobs.scheduler.daemon.MINT_RETRY_WAITS_S`); a real refusal is never retried."""


def how_a_turn_broke(exc: BaseException) -> tuple[str, str, str]:
    """`(reason, sentence, row_output)` for a turn that ended on `exc`: `refused` for a
    `MintRefused` or `LaunchRefused` (nothing ran), `crash` for anything else. The sentence
    is what a person reads; the row keeps it for a refusal and the exception for a crash."""
    if isinstance(exc, (MintRefused, LaunchRefused)):
        said = f"This turn was refused and did not run: {exc}"
        return "refused", said, said
    raised = f"{type(exc).__name__}: {exc}"
    if isinstance(exc, PolicyKeyError):
        return "crash", f"This turn stopped on a configuration error ({exc}).", raised
    return "crash", f"This turn stopped on an unexpected error ({raised}).", raised


def _post(path: str, body: dict, *, bearer: str, timeout_s: float = 5.0) -> dict:
    """POST to the gateway and decode whatever it said. `{}` on any failure to ask at
    all — every caller here already has a safe empty answer for that case, unlike
    `/authorize`'s fail-closed deny: a ROOT turn that could not mint or check a capability
    is refused by `begin_turn` rather than run on the standing bearer it holds. A parented
    launch does not either (`enter_for_launch`)."""
    return post_status(path, body, bearer=bearer, timeout_s=timeout_s)[1]


_URL = re.compile(r"""https?://[^\s"'<>()\[\]{}\\^`|]+""")


#: How much of a message the sentinel keeps as the owner's words (`policy.MaxOwnerUtteranceRunes`);
#: what is sent is cut to it, so a pasted document cannot grow the mint past the gateway's body limit.
OWNER_TEXT_MAX_CHARS = 4096


#: What one `/turns/answer` post may carry (`policy.MaxAnswerStrings`, `policy.MaxAnswerBytes`, which refuses a post over
#: either): an answer is cut to them before it is sent, so a long mail cannot make the sentinel refuse the whole post. A
#: string over `ANSWER_STRING_MAX_BYTES` is left out: an id, an address or a subject is copied whole, a body is not.
ANSWER_MAX_STRINGS = 512
ANSWER_MAX_BYTES = 64 * 1024
ANSWER_STRING_MAX_BYTES = 1024


class _Number(str):
    """A JSON number literal as the plugin wrote it, which the sentinel spells as a call sends it back (`policy.numberText`). A `str` so it rides the walk
    below, told apart from a real string by type."""


def answer_strings(text: str) -> tuple[list[str], list[str]]:
    """`(strings, numbers)` of a plugin's answer, whole, once each, in order, cut together to what one post may carry. An answer that is JSON (one
    document, or several, since a server sends one per content block) gives its string values and booleans, and its number literals as written; keys
    and null are no text, and a number never pushes a string out of the post. Any other answer is one string."""
    docs, decoder, at = [], json.JSONDecoder(parse_int=_Number, parse_float=_Number), 0
    try:
        while (at := len(text) - len(text[at:].lstrip())) < len(text):
            doc, at = decoder.raw_decode(text, at)
            docs.append(doc)
    except (ValueError, RecursionError):
        docs = [text]
    leaves, scalars, stack = [], [], docs[::-1]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            stack.extend(reversed(list(node.values())))
        elif isinstance(node, list):
            stack.extend(reversed(node))
        elif isinstance(node, _Number):
            scalars.append(node)
        elif isinstance(node, str):
            if node.strip():
                leaves.append(node)
        elif isinstance(node, bool):
            scalars.append("true" if node else "false")
    strings, numbers, seen, size = [], [], set(), 0
    for leaf in leaves + scalars:
        number = isinstance(leaf, _Number)
        if (number, leaf) in seen:
            continue
        # surrogatepass: json.loads hands back a lone surrogate for a `\ud800` escape, which a strict encode refuses.
        width = len(leaf.encode("utf-8", "surrogatepass"))
        if width > ANSWER_STRING_MAX_BYTES:
            continue
        if len(strings) + len(numbers) == ANSWER_MAX_STRINGS or size + width > ANSWER_MAX_BYTES:
            break
        seen.add((number, leaf))
        (numbers if number else strings).append(str(leaf))
        size += width
    return strings, numbers


def answered(plugin: str, answer: str, *, timeout_s: float = 2.0) -> None:
    """Tell the sentinel what `plugin` just answered, so a string whole in it may pass to that plugin without a card.
    The bearer is the turn's own capability, which the agent holds; it holds no standing bearer, so a turn with none
    posts nothing. Never raises and says nothing back: a post that is refused, cannot be built, fails or never lands
    leaves the call the card it was (a missing pass only adds a card), and the model is shown the answer either way.
    THIS IS THE STRINGS POST AND STAYS BEST EFFORT; the text of a read is `read_posted`, which does not."""
    try:
        (strings, numbers), bearer = answer_strings(answer), capability_mod.current()
        if (strings or numbers) and bearer:
            body = wire.TurnAnswerRequest(plugin=plugin, strings=strings or None, numbers=numbers or None)
            _post("/turns/answer", wire.encode(body), bearer=bearer, timeout_s=timeout_s)
    except Exception as exc:                                              # noqa: BLE001
        logger.warning("%s's answer strings were not posted (%s); the next call asks as it would have", plugin,
                       type(exc).__name__)


#: THE TEXT OF A READ (docs/specs/read-leak.md, "How core tells the sentinel" and "Outside words in a future prompt"). Which tools' results are posted, and as what: the notes and a shell,
#: beside a plugin (`Attached.call`); the sentinel names the first two when it counts a read (`countedKind`, gateway/internal/policy/read_prints.go).
#: A web page or a search is posted as `web` too, but it is public and a research turn raises no card, so the sentinel keeps it for a spawn's brief and a standing task alone
#: (`future_prints.go`): it is never counted, and a post that fails never withholds the page (`core.agent.reads`). `recall_output` (this run's own words) and a skill are not
#: posted. A tool that returns outside words and is not here is a read path that posts nothing (`tests/tools/test_reads_posted.py` names them).
READ_SOURCES = {"memory_read": "memory", "memory_search": "memory", "bash": "shell",
                "web_fetch": "web", "web_search": "web", "WebFetch": "web", "WebSearch": "web"}

#: A chunk is at most `policy.MaxReadChunkBytes`; a longer answer goes in chunks that overlap by READ_CHUNK_OVERLAP bytes, so a run of words cut
#: by one chunk is whole in the next, up to the broker's 1 MiB. All chunks of one read are posted under its span, and so share an ordinal.
READ_CHUNK_BYTES = 64 * 1024
READ_CHUNK_OVERLAP = 512
READ_MAX_BYTES = 1 << 20

#: Each chunk may take this long, and the whole post this long, under the sentinel's wait for it (35 s: `readPostWait`). A post that is not
#: done by then has failed, and the answer is not shown.
READ_CHUNK_WAIT_S = 4.0
READ_POST_BUDGET_S = 30.0

#: What the model reads for a READ whose words the sentinel could not be told. The read's answer is not shown, so no word of it reaches a turn the
#: check cannot see (D7). It is said of a read alone, and it is true of one: a read changes nothing, so asking again is safe. A write's answer is
#: never withheld (`only_looks`), because a sentence like this one would be false of a send that went out.
NOT_RECORDED = ("This read's answer could not be recorded with the sentinel, so it is not shown. A read changes nothing: ask again if you still need it.")


def only_looks(tool: str) -> bool:
    """Whether a call can only look, so that withholding its answer costs an answer and nothing else: the notes (`memory_read`, `memory_search`).
    A shell command can do something, so its answer always reaches the model, and so does a plugin tool's unless its spec seals it as a read
    (`Attached.call`). A call that went out is never told it did not: the model would send it again."""
    return tool in ("memory_read", "memory_search")


def answer_text(text: str) -> str:
    """The words of a read as the sentinel should hash them. An answer that is JSON (one document, or several) is its keys, its strings and its
    whole numbers, one to a line, decoded: the escaped `\\n` of a JSON string would otherwise glue the last word of one line to the first of the
    next ("one\\nnext" is the token `nnext`), and a run of words that spans a line in the file would never be a run. Any other answer is itself."""
    docs, decoder, at = [], json.JSONDecoder(), 0
    try:
        while (at := len(text) - len(text[at:].lstrip())) < len(text):
            doc, at = decoder.raw_decode(text, at)
            docs.append(doc)
    except (ValueError, RecursionError):
        return text
    out, stack = [], docs[::-1]
    while stack:
        node = stack.pop()
        if isinstance(node, dict):
            for key, value in reversed(list(node.items())):
                stack.extend([value, key])
        elif isinstance(node, list):
            stack.extend(reversed(node))
        elif isinstance(node, str) and node.strip():
            out.append(node)
        elif isinstance(node, int) and not isinstance(node, bool):
            out.append(str(node))
    return "\n".join(out)


def read_chunks(text: str) -> list[str]:
    """`text` in the pieces one post carries: at most READ_CHUNK_BYTES of UTF-8 each, overlapping by READ_CHUNK_OVERLAP bytes, cut at READ_MAX_BYTES.
    A cut inside a character drops that character's half from this piece; the overlap holds it whole in its neighbour. A blank text is no chunk."""
    data = text.encode("utf-8", "replace")[:READ_MAX_BYTES]
    if not data.strip():
        return []
    chunks, start = [], 0
    while start < len(data):
        end = min(start + READ_CHUNK_BYTES, len(data))
        chunks.append(data[start:end].decode("utf-8", "ignore"))
        if end == len(data):
            break
        start = end - READ_CHUNK_OVERLAP
    return chunks


def read_posted(source: str, text: str, *, span: str, plugin: str = "") -> bool:
    """Tell the sentinel what a read returned, before the model is shown it: `source` is plugin (named by `plugin`), memory,
    shell or web, `span` the call's own id. True only when every chunk was taken. Never raises.

    UNLIKE `answered`, A FAILURE HERE MEANS A READ'S ANSWER IS NOT SHOWN (D7): the sentinel's record of what this session read is what the
    private-data check reads a search against, so a read it was never told of would be a read the check can no longer see. (The caller decides
    what a False costs: a read is withheld, a write is shown whatever, and the sentinel's wait for the post makes the gap.) No capability
    is a failure too, not a skip: every call that got here was decided by the sentinel, which needs a bearer. An empty `text` answers the
    span of a call that failed or returned nothing, so the sentinel stops waiting for it, and keeps nothing."""
    try:
        bearer = capability_mod.current()
        if not bearer or not span:
            return False
        body = wire.TurnAnswerRequest(source=source, span=span, plugin=plugin if source == "plugin" else None)
        posts = [wire.encode(dataclasses.replace(body, text=chunk)) for chunk in read_chunks(answer_text(text))] or [wire.encode(body)]
        deadline = time.monotonic() + READ_POST_BUDGET_S
        for post in posts:
            wait = min(READ_CHUNK_WAIT_S, deadline - time.monotonic())
            if wait <= 0:
                return False
            answer = _post("/turns/answer", post, bearer=bearer, timeout_s=wait)
            if answer.get("error") or not isinstance(answer.get("prints"), int):
                return False
        return True
    except Exception as exc:                                              # noqa: BLE001
        # The type, never the message: a message may quote what was being posted.
        logger.warning("a read of %s was not recorded with the sentinel (%s); it is not shown", source, type(exc).__name__)
        return False


#: The most of a recall's lines `recalled` sends, in UTF-8 bytes: the sentinel's `policy.MaxRecallTextBytes`, which reads a text within four bytes of it as cut
#: (a character the cut splits is dropped).
RECALL_TEXT_BYTES = 32 << 10


def recalled(notes: int, *, text: str = "", outside: bool = False, timeout_s: float = 2.0) -> bool:
    """Tell the sentinel, before the model runs, that this turn is about to be handed `notes` lines the memory search found for it
    (`/turns/recalled`): no tool call reads them, so this is the chat's private read, and its posture holds until Start clean. `text` is those
    lines: the sentinel keeps their words, hashed, so a background task whose brief carries none of them holds no recall, unless `outside` says a
    line is labelled `[outside]` or `[tainted-derived]` (a brief written after it may have been steered by it). True when the
    notes may be handed: the sentinel took it, or there is no capability (a process with no sentinel) or nothing to tell. A SENTINEL THAT DOES
    NOT ANSWER HAS NOT TAKEN IT: False, and the caller hands the turn no notes, as a read the sentinel was not told of is not shown
    (`read_posted`)."""
    bearer = capability_mod.current()
    if notes <= 0 or not bearer:
        return True
    status, payload = post_status("/turns/recalled", wire.encode(wire.TurnRecalledRequest(
        notes=notes, text=text.encode("utf-8", "replace")[:RECALL_TEXT_BYTES].decode("utf-8", "ignore") or None, outside=outside or None)),
        bearer=bearer, timeout_s=timeout_s)
    if status == 200 and not payload.get("error"):
        return True
    logger.warning("the sentinel did not take this turn's recalled notes (%s); the turn is not handed them", status or "no answer")
    return False


def short_id(trace_id: str) -> str:
    """The first eight characters of a trace's own id, which is how a caller's name in the vault's trail tells one turn from the next. A task occurrence's trace is
    `task-leg:<id>`, and the prefix is the same for every occurrence, so it is left off: eight characters of it would name no occurrence at all."""
    return trace_id.removeprefix(gateway_client.TASK_LEG_PREFIX)[:8]


def owner_urls(text: str) -> list[str]:
    """The absolute URLs in what the owner typed, in order, once each: the turn's handles."""
    return list(dict.fromkeys(u.rstrip(".,;:!?") for u in _URL.findall(text or "")))


class Capability(str):
    """A minted capability, and the posture the sentinel gave the turn with it. A plain `str`
    wherever a capability is used; only a launch reads `posture`."""

    posture: posture_mod.Posture | None = None


def begin_turn(trace_id: str, *, parent_trace_id: str = "", parent_span_id: str = "",
               depth: int = 0, ttl_s: float = 0.0, scope: str = "",
               timeout_s: float = 5.0, job: str = "", owner_text: str = "",
               session_id: str = "", task: str = "", mode: str = "", plan_approved: bool = False) -> str:
    """Mint a capability for `trace_id`, as the trusted caller (the gateway's own bearer).
    A process holding the standing bearer that gets nothing back (gateway down, timeout, 5xx,
    a refusal) raises `MintRefused`: a turn does not run under the standing bearer. "" only
    where no bearer is held at all (a bare dev run). A parented launch is never minted here
    (`enter_for_launch`). `job` names a policy `jobs` entry: the principal is `job:<name>`. `task` names a standing task the owner agreed to: the principal is
    `task:<name>`, minted only against the terms the console wrote (`core.security.taskterms`), and it carries no `owner_text` or `session_id`.
    `owner_text` is what the owner typed, never the model's words or a tool's result: its URLs ride as
    `urls` (`owner_urls`), and under a `session_id` the text itself rides too, as the words an outbound
    string must come from once the session has read the internet. `session_id` is the chat session the
    turn runs in: the sentinel keeps the session's posture beside the trace's, and a re-mint (a resume)
    restates it. The answer's posture rides on the returned `Capability`.

    `mode` is the chat's permission mode AS THE OWNER'S OWN REQUEST NAMED IT (`core.agent.loop.mode`), with `plan_approved`: the sentinel binds it to
    the trace and the chat, and it is the only way a mode that widens reaches the sentinel (`gateway/internal/policy/modes.go`). Never a row
    of the database, which the agent writes: "" states none, and the sentinel keeps the chat's last stated mode, else Manual.

    `parent_span_id` and `depth` are THIS CALLER'S OWN SAY, read off the same run row
    `parent_trace_id` already comes from — every re-mint (a resume, a retry) states the
    lineage it always had, rather than trusting the gateway's own `known` map to remember
    it, which does not survive a restart or outlive 20 minutes. `scope` names an entry of the
    policy's scopes: a resumed leg restates the one it was spawned with, read off its run row.
    """
    body = wire.encode(wire.TurnBeginRequest(
        trace_id=trace_id, parent_trace_id=parent_trace_id or None,
        parent_span_id=parent_span_id or None, depth=depth or None,
        ttl_s=ttl_s if ttl_s > 0 else None, scope=scope or None, job=job or None,
        task=task or None, urls=owner_urls(owner_text) or None, session_id=session_id or None,
        owner_text=owner_text[:OWNER_TEXT_MAX_CHARS] if session_id and owner_text.strip() else None,
        mode=mode or None, plan_approved=True if mode and plan_approved else None))
    bearer = gateway_client._standing_bearer()
    payload = _post("/turns/begin", body, bearer=bearer, timeout_s=timeout_s)
    cap = Capability(payload.get("capability") or "")
    if not cap and bearer:
        # AN ANSWER WITH AN ERROR IS A REFUSAL; NO ANSWER AT ALL IS THE SENTINEL NOT BEING THERE (`_post` says `{}` for any failure to ask), which a later ask can fix.
        refused = MintRefused if payload.get("error") else MintUnavailable
        raise refused(f"{trace_id} was not minted a capability "
                      f"({payload.get('error') or 'the gateway could not be asked'}); a turn "
                      f"does not run under the standing bearer")
    cap.posture = posture_mod.parse(payload.get("posture"))
    return cap


class PerformRefused(MintRefused):
    """The sentinel would not mint the capability that runs a parked call, and `says` is why in the owner's words: the run is still going, the
    task was removed, the park was spent or is no longer open. Nothing was decided: the card stays."""

    def __init__(self, says: str, *, status: int = 0) -> None:
        super().__init__(says)
        self.says, self.status = says, status


def post_status(path: str, body: dict, *, bearer: str, timeout_s: float = 5.0) -> tuple[int, dict]:
    """POST to the sentinel and say what it answered: `(0, {})` when it could not be asked at all, and `{}` for a body that is not a JSON object. THE ONE POST OF THE SENTINEL'S `/turns/*` AND
    `/provenance/*` DOORS (`core.security.provenance` reads the status too, because a 200 that says nothing is enforced and a 5xx are not the same answer)."""
    try:
        status, raw = gateway_client._call(path, body, timeout_s, bearer=bearer)
    except gateway_client._GatewayError:
        return 0, {}
    if raw is None:
        return status, {}
    try:
        payload = json.loads(raw.decode("utf-8"))
    except ValueError:
        return status, {}
    return status, payload if isinstance(payload, dict) else {}


#: The owner's words for each refusal of the perform mint, keyed on what the sentinel's sentence says (`gateway/internal/server/parks.go`).
_PERFORM_WORDS = (
    ("terms can no longer be read", "This task's terms could not be read just now, so this card could not be run and nothing was decided. Try again; if it stays, look at the task."),
    ("still going", "The run is still going. Try this card again when it has finished."),
    ("another step", "Another step of this run is being run. Try this card again when that one has finished."),
    ("task was removed", "This task was removed, so this card can no longer be run."),
    ("was spent", "This card was already used."),
    ("no open park", "This card is no longer waiting: it was closed or it expired."),
)


def begin_perform(park_id: str, *, timeout_s: float = 5.0) -> "Capability":
    """Mint the capability that runs ONE parked call, once, with no model (`/turns/begin {park}`). The trace, the task and the call come from the
    sentinel's own file for the park; the body carries nothing else. Raises `PerformRefused` with the owner's words when it does not mint, so the
    caller decides nothing: the mint comes BEFORE the decision (docs/specs/park-resume.md, "One tap, one call"), and a refused tap leaves the card where it was."""
    bearer = gateway_client._standing_bearer()
    status, payload = post_status("/turns/begin", wire.encode(wire.TurnBeginRequest(park=park_id)), bearer=bearer,
                                  timeout_s=timeout_s)
    cap = Capability(payload.get("capability") or "")
    if cap and bearer:
        cap.posture = posture_mod.parse(payload.get("posture"))
        return cap
    why = str(payload.get("error") or "")
    for needle, words in _PERFORM_WORDS:
        if needle in why:
            raise PerformRefused(words, status=status)
    raise PerformRefused("The sentinel could not be asked to run this card, so nothing was decided." if not status else
                         "The sentinel would not run this card, so nothing was decided.", status=status)


def say(trace_id: str, session_id: str, owner_text: str, *, timeout_s: float = 5.0) -> bool:
    """Tell the sentinel what the owner typed while this turn was running: `/turns/begin`'s `owner_text` and `urls` for a message that arrives
    after the turn began, so an outbound string can be traced to it as to the first. Only the console's own call, from the HTTP request that
    carried the words: never a row of the agent's database, which the agent can write. True when the sentinel kept them; a message that was
    not confirmed still reaches the model, but a later outbound string quoting it asks. Never raises."""
    if not owner_text.strip() or not session_id:
        return False
    body = wire.encode(wire.TurnSayRequest(trace_id=trace_id, session_id=session_id,
                                           owner_text=owner_text[:OWNER_TEXT_MAX_CHARS],
                                           urls=owner_urls(owner_text) or None))
    status, payload = post_status("/turns/say", body, bearer=gateway_client._standing_bearer(), timeout_s=timeout_s)
    return status == 200 and payload.get("said") is True


def end_turn(trace_id: str, *, timeout_s: float = 5.0) -> None:
    """Tell the gateway this trace is over. Never raises: a release that did not land
    costs a run grant that lives until its own TTL backstop, same as a missed
    `/grants/release` already does."""
    _post("/turns/end", wire.encode(wire.TurnEndRequest(trace_id=trace_id)), bearer=gateway_client._standing_bearer(),
         timeout_s=timeout_s)


class GuardUnreachable(RuntimeError):
    """The sentinel could not be asked whether a capability is live (down, refused, silent): not an answer of "no". The caller that fails closed still refuses, but says
    the guard is away rather than that the bearer is bad."""


def check_turn(capability: str, *, timeout_s: float = 5.0) -> tuple[bool, str]:
    """Ask whether `capability` is live right now. `(ok, trace_id)`. Asked fresh every
    time — never cached — which is what makes a revocation immediate. A sentinel that cannot be asked is `(False, "")`: no capability is live that nobody can vouch for."""
    try:
        ok, trace_id, *_ = who_holds_turn(capability, timeout_s=timeout_s)
    except GuardUnreachable:
        return False, ""
    return ok, trace_id


def who_holds_turn(capability: str, *, timeout_s: float = 5.0) -> tuple[bool, str, str, str, float | None]:
    """`check_turn`, plus what the capability was minted as: `(ok, trace_id, principal, root, budget_usd)`, e.g.
    `svc:console` or `job:verify-chain`. The principal is "" from a gateway that predates the field, which a caller must
    treat as "not named", never as an error. `root` is the original task the capability descends from (a subagent's
    names the run that started it), and `budget_usd` is the most that run may spend on a metered model: None for a
    capability that is not a task's, 0 for a task that stays on this machine. Raises `GuardUnreachable` when the sentinel cannot be asked or answers nothing."""
    payload = _post("/turns/check", wire.encode(wire.TurnCheckRequest(capability=capability)),
                    bearer=gateway_client._standing_bearer(), timeout_s=timeout_s)
    if not payload:                                  # every answer the sentinel gives, a refusal too, carries its `version`: `{}` is no answer
        raise GuardUnreachable("the sentinel did not answer")
    raw = payload.get("budget_usd")
    budget = float(raw) if isinstance(raw, (int, float)) and not isinstance(raw, bool) else None
    return (bool(payload.get("ok")), str(payload.get("trace_id") or ""),
            str(payload.get("principal") or ""), str(payload.get("root_trace_id") or ""), budget)


def child_turn(parent_capability: str, child_trace_id: str, parent_span_id: str, *,
               scope: str = "", timeout_s: float = 5.0) -> str:
    """Mint a capability for a subagent's own trace. THE PARENT'S LIVE CAPABILITY IS THE
    BEARER — nobody else may say whose child a trace is. `parent_span_id` is the spawning
    call's own span, required: the one piece of lineage the parent's capability does not
    already carry, and what tells a sibling task's span from this one's. "" when the parent
    was not live, or on any failure to ask. `scope` limits the child to a named policy scope; it
    may only narrow the parent's, or the gateway mints nothing."""
    return child_turn_answer(parent_capability, child_trace_id, parent_span_id, scope=scope,
                             timeout_s=timeout_s)[0]


def child_turn_answer(parent_capability: str, child_trace_id: str, parent_span_id: str, *,
                      scope: str = "", timeout_s: float = 5.0) -> tuple[str, str]:
    """`child_turn`, plus the gateway's own reason when it minted nothing: `(capability,
    reason)`, `reason` "" when one was minted."""
    body = wire.encode(wire.TurnChildRequest(trace_id=child_trace_id, parent_span_id=parent_span_id,
                                             scope=scope or None))
    payload = _post("/turns/child", body, bearer=parent_capability, timeout_s=timeout_s)
    cap = str(payload.get("capability") or "")
    if cap:
        return cap, ""
    return "", str(payload.get("error") or "the gateway could not be asked")


def stop_if_refused(trace_id: str) -> None:
    """Raise `LaunchRefused` when this launch's `/turns/child` was refused, so the run settles
    as an error carrying the gateway's reason instead of running without a capability."""
    reason = capability_mod.refusal()
    if reason:
        raise LaunchRefused(f"{trace_id} was refused a child capability and does not fall back "
                            f"to a trusted mint: {reason}")


def enter_for_launch(trace_id: str, parent_trace_id: str = "", owner_text: str = "",
                     session_id: str = "", mode: str = "", plan_approved: bool = False):
    """What `runbus.launch` needs to run a turn under a capability: `(context, end)`.

    Mints one for `trace_id` UNLESS a capability is already ambient — inherited from
    whoever called `launch()` (the agent's own `/turn` handler relaying the console's own
    mint, or a subagent's `/turns/child`) — in which case this mints nothing and reuses it,
    which is what makes "the host lane mints for itself" and "a child reuses its parent's"
    the same mechanism rather than two.

    A LAUNCH WHOSE `/turns/child` WAS REFUSED NEVER MINTS HERE. `/turns/begin` takes the
    caller's stated lineage and enforces no depth ceiling, so falling back to it would turn
    a deliberate child refusal into a mint. A parented launch with nothing ambient mints
    nothing at all, and a refusal on record (`capability.refused`) rides in the returned
    context for `stop_if_refused`.

    `context` is a `contextvars.Context` to run the launched thread in (it already carries
    whichever capability applies, since a plain thread does not inherit one); `end` is a
    no-op unless THIS call minted the capability, because one inherited from the caller
    ends with the caller's own trace, never with this launch.
    """
    if capability_mod.current():
        return capability_mod.snapshot_with(""), (lambda: None)
    if parent_trace_id:
        if gateway_client._standing_bearer() and not capability_mod.refusal():
            # WHAT THE CHILD WOULD PRESENT IS THE STANDING BEARER, the trusted door's key with
            # no lineage: a child does not run under it, so the run stops like a refusal.
            with capability_mod.refused(
                    f"{trace_id} names parent {parent_trace_id} but holds no capability; this "
                    f"process holds the standing bearer and a child does not run under it"):
                return capability_mod.snapshot_with(""), (lambda: None)
        return capability_mod.snapshot_with(""), (lambda: None)
    try:
        cap = begin_turn(trace_id, owner_text=owner_text, session_id=session_id, mode=mode, plan_approved=plan_approved)
    except MintRefused as exc:
        # THE LAUNCH RUNS NOTHING: its row and topic are already open, so the refusal rides in
        # the context and the worker's `stop_if_refused` settles the run as an error.
        with capability_mod.refused(str(exc)):
            return capability_mod.snapshot_with(""), (lambda: None)
    if not cap:
        return capability_mod.snapshot_with(""), (lambda: None)
    with posture_mod.use(getattr(cap, "posture", None)):
        return capability_mod.snapshot_with(cap), (lambda: end_turn(trace_id))
