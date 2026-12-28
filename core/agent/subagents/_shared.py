"""What every split of `core/agent/subagents/tasks.py` needs: the constants, `SpawnRefused`, the
spawn's own CAS, and the handful of tiny launch/deliver helpers more than one sibling calls.

A LEAF, ON PURPOSE. `retry.py`, `slots.py`, `spawn.py`, `legs.py`, `delivery.py` and
`follower.py` each import from here at module level, and this module must never import any
of them back at module level — that is exactly the cycle that made `core.agent.subagents.tasks`
itself unsafe as the shared base: whichever of the six a caller imported FIRST would load
`tasks.py` as a side effect (to get these same constants), and `tasks.py`'s own bottom
re-export of the OTHER five would then find the first one still mid-import and fail. This
module settles that by being the one thing importable in any order: `_start_on_this_process`
and `_deliver_from_the_row` reach `delivery.py`/`follower.py` only inside the function body,
resolved at call time, long after every module here is fully loaded. `core.agent.loop.runbus` is
deferred there too — it imports `core.agent.subagents.tasks` at its own module level, which is
this same cycle one hop further round.

`core.agent.subagents.tasks` re-exports every name below for external callers; nothing internal to
this package should need `core.agent.subagents.tasks` itself.
"""

from __future__ import annotations

import concurrent.futures
import contextlib
import logging
import json
import sqlite3

from core.security import rails
from core.types import TASK_MODEL_CALLS, Caps, new_id, now_ms
from core.db import migrate as migrations

logger = logging.getLogger(__name__)

__all__ = ["KIND", "MAX_DEPTH", "SLICE_S", "REPORT_CAP_TOKENS",
           "DEFER_CAP_S", "spawn_limit", "HEAVY_TOOL", "WITHHELD", "TASK_MAKING", "FOREGROUND_ONLY", "FOLLOWUP_KIND", "NO_THREAD_SOURCES",
           "CAPS", "WAIT_BUDGET_S", "SPEC_CHECKPOINT", "NOTE", "BRIEF_FRAME", "SpawnRefused",
           "create_row", "kept_scope", "spec_payload"]

#: `runbus.launch(kind=...)`, `messages.kind`, the frame name: one word everywhere.
KIND = "subagent"

#: How deep a background task may start another, read from the policy key
#: `max_subagent_depth` (`config/policy.json`) — the same key the gateway enforces on its side
#: of the door. With the shipped 1 a turn may start a task and a task may not. The key is
#: required: a policy without it (or with anything but a positive integer) stops this import,
#: naming the key, so the process does not start rather than run with a limit nobody wrote.
#: Raising it is the owner editing the policy and a new proof of the stop walk.
#: Depth is one working value: a task is never offered spawn, so raising the key only moves
#: the gateway's /turns/child refusal. It is read at import: the agent applies a change on
#: restart, while the gateway applies it on /reload.
MAX_DEPTH = rails.required_positive_int("max_subagent_depth")

#: How many subagents run at once is the settings lever `subagents.slots`
#: (`core/settings/store.py`), clamped to the policy ceiling `max_subagent_slots`; the number
#: in force is `core.agent.subagents.slots.effective_slots`. More than a few would queue the free
#: lane's quota behind background work the owner is not watching.

#: The longest a slot wait sleeps before it reads the stop again — `chain._SLICE_S`'s bound,
#: so a stop reaches a queued subagent as fast as it reaches a rate-limit wait.
SLICE_S = 1.0

#: The report's length in the thread, in tokens. The whole answer is in the trace.
REPORT_CAP_TOKENS = 1200
_CHARS_PER_TOKEN = 4

#: How long `deliver_leg` holds a report behind a foreground turn before appending anyway: the
#: longest a watched turn may run (`agent.max_report_defer_seconds`). Past it the turn is stuck,
#: and a report withheld for ever is worse than one out of order.
DEFER_CAP_S = float(rails.agent_required_positive_int("max_report_defer_seconds"))
_DEFER_POLL_S = 0.2

#: A settled foreground run whose transcript row has not landed yet is still "live" for this
#: long. Its row is written just after its run row settles — by the door, in the room lane —
#: and a report that slid into that gap would sit between a question and its answer. That
#: write can itself wait out SQLite's busy timeout (`migrate.connect`) behind another writer,
#: so the bound is two of those waits plus a minute's margin: the row-absent check is the
#: condition, and this only stops a turn whose answer never came from blocking for ever.
_BUSY_TIMEOUT_S = 30
_ANSWER_GRACE_MS = (2 * _BUSY_TIMEOUT_S + 60) * 1000

#: How far back the console's boot looks for a leg nobody delivered (`agent.catch_up_window_ms`):
#: a parked card can be decided for a day, and its resumed leg ends after that.
_CATCH_UP_MS = rails.agent_required_positive_int("catch_up_window_ms")

#: A follower waits this long for a row whose stream it lost (`agent.follower_patience_seconds`)
#: — a subagent's own wall clock plus a full slot queue, which a foreground relay's wait is not.
_FOLLOWER_PATIENCE_S = float(rails.agent_required_positive_int("follower_patience_seconds"))


#: How many background tasks one run may start when the policy does not say
#: (`agent.max_spawned_tasks`). Counted in the spawn's own statement, so a turn that asks for
#: one more is told so rather than raced past it.
_DEFAULT_SPAWN_LIMIT = 4


def spawn_limit() -> int:
    """The most background tasks one run may start: `agent.max_spawned_tasks` in the policy,
    else 4. Read at each call, so an edit to the policy file takes effect without a restart."""
    return rails.agent_optional_positive_int("max_spawned_tasks") or _DEFAULT_SPAWN_LIMIT

#: The tools that write a new task. A task run (a scheduled job's, or a background task a chat started) is never offered one: "a task can't create another task" is a promise the
#: Tasks page makes, so it is held here (`offered`) and again at the door (`POST /courier/task` refuses a task run's call, `is_task_run`).
TASK_MAKING = frozenset({"create_standing_task"})

#: What a background task is never offered: another spawn (`MAX_DEPTH`), a memory write or an edit of memory's head
#: (see `core.agent.subagents.tasks`'s module docstring; the parent decides what is remembered), and the owner's whole-note verbs: a spawned
#: child never deletes or moves a note, whatever card it could raise; nor the chat's own record and this machine's state, which a brief never needs; nor `save_report`: the
#: parent saves the page from the task's report, in the chat where its line is drawn. THE ONE RULE for what a task gets: every
#: other registry tool is offered to it, so a tool added to the registry, the policy and the
#: effects table reaches a task the way it reaches a turn (`offered`).
#: The tool that starts a Heavy group (`core.agent.subagents.heavy`). Offered only to a foreground chat turn the owner flagged Heavy.
HEAVY_TOOL = "heavy"

WITHHELD = frozenset({"spawn", HEAVY_TOOL, "join", "memory_write", "memory_edit_head", "delete_note", "move_note", "history_read", "system_state",
                      "save_report"}) | TASK_MAKING

#: Offered to a foreground chat turn only — a job has no thread for a report to land in.
FOREGROUND_ONLY = frozenset({"spawn", HEAVY_TOOL, "join"})

#: `messages.kind` of a parent's follow-up turn's question (`core.agent.subagents.followup`). A run that answers one is offered neither `FOREGROUND_ONLY` nor
#: `TASK_MAKING` (`spawn._offered_by_role`): what a report says cannot start the next task, and with it a chain of turns nobody asked for.
FOLLOWUP_KIND = "followup"

#: Sources whose conversation nobody reads a background report in: the compat face answers
#: an outside client once, and a report landing in its row would never reach anybody.
NO_THREAD_SOURCES = ("openai",)

#: A background task's own caps: `agent.max_task_tokens`, `agent.max_task_tool_calls`,
#: `agent.max_task_wall_clock_seconds` and `TASK_MODEL_CALLS`. `max_budget_usd` is not here: it is the parent's or the
#: default, whichever is tighter (`request_for`).
CAPS = Caps(max_tokens=rails.agent_required_positive_int("max_task_tokens"),
            max_tool_calls=rails.agent_required_positive_int("max_task_tool_calls"),
            max_wall_clock_s=float(rails.agent_required_positive_int("max_task_wall_clock_seconds")), max_model_calls=TASK_MODEL_CALLS)

#: How long a background task's chain may wait out rate limits (`agent.max_task_wait_seconds`):
#: under quota pressure it is slow, not dead. A watched turn keeps `model.TURN_MAX_RETRY_AFTER_S`.
WAIT_BUDGET_S = float(rails.agent_required_positive_int("max_task_wait_seconds"))

#: The checkpoint kind a spawn records its spec under — how hard to try and whether the web
#: was asked for — so a retry of a stuck task asks for the same (`escalate_if_stuck`).
SPEC_CHECKPOINT = "subagent_spec"

#: What the model is told a spawn does, in the answer it gets back at once. THE SECOND SENTENCE IS WHAT KEEPS ONE FILE FROM ASKING TWICE: a parent that did the task's own
#: write while the task waited on its card put two cards for one path in front of the owner; the task asks for its own approval, so the turn waits for it.
NOTE = "Runs in the background; its report lands in this chat. It asks for its own approvals, so do not do its work yourself while it runs: wait for its report."

#: What a background task is asked, in plain words: its title, then the task as the turn wrote it. It sees nothing else of the conversation, so the
#: task has to be the whole brief (the context tells it it is a background task). `retry._the_task_it_was_given` reads the task back from behind the head.
BRIEF_FRAME = "Background task: {title}\n\n{task}"


class SpawnRefused(Exception):
    """The spawn did not happen. `code` is the error the model is told (`spawn-…`)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def create_row(conn: sqlite3.Connection, parent_trace_id: str, parent_span_id: str | None, *,
               title: str, effort: str | None = None, route_why: str | None = None,
               task: str = "", trace_id: str | None = None) -> str:
    """Insert the subagent's `runs` row, `queued`, and answer its trace id. The spawn CAS.

    The child inherits the parent's conversation, namespace, tier and mode (`mode`,
    `plan_approved`: a resumed parent leg has no request mode), sits one level deeper,
    and is written ONLY IF the parent is still `queued`/`running` with no stop on it — in the
    same statement, so a stop landing between a check and an insert cannot slip a child past
    it. Raises `SpawnRefused('spawn-nested')` at `MAX_DEPTH` and `SpawnRefused('spawn-stopped')`
    for a parent that is over, stopped or unknown.
    """
    parent = conn.execute("SELECT depth FROM runs WHERE trace_id = ?",
                          (parent_trace_id,)).fetchone()
    if parent is None:
        raise SpawnRefused("spawn-stopped", f"no run {parent_trace_id} to start a task under")
    if int(parent["depth"] or 0) + 1 > MAX_DEPTH:
        raise SpawnRefused("spawn-nested", "a background task cannot start another")
    limit = spawn_limit()
    if _children(conn, parent_trace_id) >= limit:
        raise SpawnRefused("spawn-limit", _at_the_limit(limit))
    child = trace_id or new_id()
    # The depth and the count are in the statement too, as the backstop to the reads above:
    # the CAS is the one place a limit cannot be raced past. The anchor is the parent's — the
    # question the parent turn answers — so the report hangs under that turn's branch.
    with conn:
        applied = conn.execute(
            "INSERT INTO runs (trace_id, task, ns, tier, adapter, started_ts, status, source, "
            "conversation_id, parent_trace_id, parent_span_id, depth, title, effort, route_why, "
            "anchor_message_id, mode, plan_approved) "
            "SELECT ?, ?, p.ns, p.tier, '', ?, 'queued', ?, p.conversation_id, p.trace_id, ?, "
            "       p.depth + 1, ?, ?, ?, p.anchor_message_id, p.mode, p.plan_approved "
            "FROM runs p WHERE p.trace_id = ? AND p.status IN ('queued', 'running') "
            "AND p.cancel_requested_ms IS NULL AND p.depth + 1 <= ? "
            "AND (SELECT COUNT(*) FROM runs c WHERE c.parent_trace_id = p.trace_id) < ?",
            (child, (task or title)[:4000], now_ms(), KIND, parent_span_id, title[:200],
             effort, route_why, parent_trace_id, MAX_DEPTH, limit)).rowcount
    if not applied:
        if _children(conn, parent_trace_id) >= limit:
            raise SpawnRefused("spawn-limit", _at_the_limit(limit))
        raise SpawnRefused("spawn-stopped", "the run that asked for this task was stopped")
    return child


def _at_the_limit(limit: int) -> str:
    return f"this turn has started {limit} background tasks, the most one turn may"


def _children(conn: sqlite3.Connection, parent_trace_id: str) -> int:
    return int(conn.execute("SELECT COUNT(*) FROM runs WHERE parent_trace_id = ?",
                            (parent_trace_id,)).fetchone()[0])


def spec_payload(effort: str, web: bool, scope: str = "", kind: str = "task", plugin: str = "") -> dict:
    """What a spawn or a retry checkpoints under `SPEC_CHECKPOINT`. `scope`, `kind` and `plugin` are
    written only when set, so an unscoped, ordinary task's checkpoint is the one it always was."""
    return {"effort": effort, "web": web, **({"scope": scope} if scope else {}),
            **({"kind": kind} if kind != "task" else {}), **({"plugin": plugin} if plugin else {})}


def kept_scope(conn: sqlite3.Connection, trace_id: str, *, required: bool = False) -> str:
    """The scope this task was spawned with, read off its own spec checkpoint: "" for a task
    that has none (a checkpoint from before scopes carries no key; no checkpoint is a task
    nobody gave a spec). `required` is for a task that IS a subagent: every spawn checkpoints
    before it launches, so a missing checkpoint there means the write failed, and it raises
    like an unreadable one. The ONE read every re-mint of a task's capability goes through — a
    retry, a resumed leg, a spawn's child — because a leg that drops its scope is widened.

    IT FAILS CLOSED. A checkpoint that exists and cannot be read — a database error, a payload
    that is not a JSON object, a `scope` that is not a string — might have carried a scope,
    so it raises `MintRefused` and the caller mints nothing; "" there would run the leg wide.
    """
    from core.security.turn import MintRefused

    try:
        row = conn.execute(
            "SELECT payload FROM checkpoints WHERE trace_id = ? AND kind = ? "
            "ORDER BY seq DESC LIMIT 1", (trace_id, SPEC_CHECKPOINT)).fetchone()
        if row is None:
            if required:
                raise MintRefused(f"task {trace_id} has no spec checkpoint, so its scope is "
                                  f"unknown and it is not minted unscoped")
            return ""
        spec = json.loads(row[0])
    except (sqlite3.Error, ValueError, TypeError) as exc:
        raise MintRefused(f"the scope of task {trace_id} could not be read "
                          f"({type(exc).__name__}), so it is not minted unscoped") from exc
    scope = spec.get("scope", "") if isinstance(spec, dict) else None
    if not isinstance(scope, str):
        raise MintRefused(f"the spec checkpoint of task {trace_id} is not an object with a "
                          f"string scope, so it is not minted unscoped")
    return scope


def _db_path_of(conn: sqlite3.Connection):
    return conn.execute("PRAGMA database_list").fetchone()[2]


def _connect(db_path):

    return migrations.connect(db_path)


def _start_on_this_process(db_path, request, *, label: str, conversation_id: str | None,
                           capability: str = "") -> concurrent.futures.Future:
    """THE ONE PLACE THIS PACKAGE STARTS A RUN, and it can only start a background one.

    A spawn and a host-lane retry both come through here, so the kind is not a parameter:
    `kind=KIND` is what keeps a subagent off the conversation lock and out of "what this
    conversation is doing", and a caller that could pass `kind="chat"` would have a second
    place in the product that starts a chat turn. `tests/repo/test_one_turn_one_home.py` counts
    this module as the third home — the background kind's — and pins that it holds exactly
    one launch, with this kind.
    """
    from core.agent.loop import runbus as runbus_mod
    from core.agent.subagents.delivery import finish_here
    from core.security import capability as capability_mod
    from core.security import turn as turn_mod

    # A CHILD CAPABILITY, ASKED FOR WITH THE PARENT'S OWN — never the gateway's token, so
    # a task cannot mint one for a trace nobody spawned. No live parent: "" falls through
    # `use`'s own no-op, leaving whatever is already ambient (there is none) alone, and
    # `runbus.launch` mints nothing for a parented row (`turn.enter_for_launch`). A LIVE PARENT WHOSE DERIVATION FAILED IS DIFFERENT: `use("")`
    # would leave the PARENT's own capability ambient, and every gateway call the child
    # makes would then be refused `trace-not-yours` against a trace that is not the
    # parent's — so that case is `clear()`, never `use("")`.
    parent_capability = capability_mod.current()
    child_capability = ""
    if capability:
        # THIS RUN'S OWN, minted by the caller from the row's lineage (a retry launched from
        # inside the stuck child's delivery has only that child's capability ambient, which
        # is no parent to ask /turns/child with).
        child_capability = capability
        cm = capability_mod.use(capability)
    elif not parent_capability:
        cm = capability_mod.use("")
    else:
        # THE SPAWNING SPAN, OFF THE ROW `create_row` ALREADY WROTE IT TO — the gateway
        # binds a child's capability to it, so a later call under this capability that
        # claims a DIFFERENT span (a sibling's) is refused, never admitted on the parent's
        # own say-so alone.
        with contextlib.closing(_connect(db_path)) as own:
            row = own.execute("SELECT parent_span_id FROM runs WHERE trace_id = ?",
                              (request.trace_id,)).fetchone()
        parent_span_id = (row["parent_span_id"] if row else "") or ""
        if not parent_span_id:
            # THE GATEWAY REFUSES THIS: /turns/child requires parent_span_id, so a spawn
            # whose own row carries none mints no capability at all — logged here, because
            # the row's own write (`create_row`) is the one place that could have caught
            # it, and silently clearing the capability below reads the same as any other
            # failed mint.
            logger.warning("spawning %s under %s with no parent_span_id on its own row; "
                           "its capability will not mint", request.trace_id, parent_capability)
        with contextlib.closing(_connect(db_path)) as own:
            scope = kept_scope(own, request.trace_id)
        child_capability, why = turn_mod.child_turn_answer(
            parent_capability, request.trace_id, parent_span_id, scope=scope)
        # A REFUSAL IS KEPT, NOT RETRIED THROUGH THE TRUSTED DOOR: the launch settles as an
        # error carrying the gateway's reason (`turn.enter_for_launch`).
        cm = capability_mod.use(child_capability) if child_capability else capability_mod.refused(why)

    # THE CHILD'S OWN CAPABILITY ENDS WHEN ITS OWN RUN SETTLES, never with the parent
    # (capability.Store.End does not cascade) — ambient here means `runbus.launch`'s own
    # `enter_for_launch` reuses it rather than minting, so its own ender is a no-op and
    # this `after` is what actually ends it, covering a parked task's resume re-mint too.
    #
    # NOT IN THE AGENT. `/turns/end` ends any trace's capability, so the agent role is not granted it (`config/policy.json`, `services.sentinel`), and each child it
    # ended drew one `service-not-granted` refusal with no tool in it, a "a call" row in Activity. The console's follower ends the capability
    # with the standing bearer (`follower.follow_in_the_room`), and the sentinel's own lifetime for a capability bounds a door outage. The route is not granted to the agent for this.
    from core import runtime

    after = (lambda: turn_mod.end_turn(request.trace_id)) if child_capability and runtime.service_role() != "agent" else None
    with cm:
        return runbus_mod.launch(db_path, request, kind=KIND, label=label,
                                 finish=finish_here(), conversation_id=conversation_id,
                                 after=after)


def _deliver_from_the_row(db_path, trace_id: str) -> None:
    from core.agent.subagents.delivery import deliver_leg
    from core.agent.subagents.follower import _outcome_from_the_row

    with contextlib.closing(_connect(db_path)) as own, contextlib.suppress(Exception):
        deliver_leg(own, _outcome_from_the_row(own, trace_id))
