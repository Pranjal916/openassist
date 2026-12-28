"""Background tasks a turn starts: the parent link, the slots, and who writes the thread.

A subagent is an ordinary run with a parent link (own `runs` row, trace, cards and caps), so every loop
guardrail applies. This package adds what a second worker in one conversation needs:

* The spawn is a compare-and-swap (`create_row`): the child row is inserted only while the parent is going
  and not stopped. Nesting is refused at `MAX_DEPTH`.
* Slots (`SubagentSlots`): two tasks at a time, room-wide, taken before the work starts; one while a rate
  limit is waited out.
* The door writes the thread (`deliver_leg`): the room never writes `messages`. The door follows a task's
  trace (`follow_in_the_room`) and appends one `kind='subagent'` row per leg end, after any foreground
  answer; on a host the same function is the in-process `finish`. A report lists the pages its task read,
  from its own trace (`subagentsources`), never from its model's words.
* The `spawn` tool is offered to a foreground chat turn only (`offered`), returns at once, and launches a
  run whose request is stated once (`request_for`), never reaching further than its parent.
* A stuck light task is retried once (`escalate_if_stuck`), as a sibling on the chat chain.
* A subagent writes no memory: page text in the shared `/workspace` is not "outside" once a task reads it.

Who sees a subagent (migration 092): parents only for the live-run reads, the conversation lock, the title,
the question-namespace recompute and the owner's-words readers; subagents included for `sessions.history`,
cost and Activity, `sessions.delete` and the thread.

This module is a pure re-export of `_shared.py`, `retry.py`, `slots.py`, `spawn.py`, `legs.py`, `delivery.py`
and `follower.py`; no sibling imports it.
"""

from __future__ import annotations

from core.runs.subagent_rows import SCHEMA_VERSION, is_subagent, parent_of, schema_ready
# The names this file's own code and `__all__` use.
from core.agent.subagents._shared import (
    KIND, HEAVY_TOOL, MAX_DEPTH, spawn_limit, WITHHELD, TASK_MAKING, FOREGROUND_ONLY, CAPS,
    WAIT_BUDGET_S, SpawnRefused, create_row,
)
# EVERY OTHER name `_shared.py` holds, public and private: this file is the package's whole
# surface, and a caller reaching for any name the old single `tasks.py` used to define —
# `subagents.SPEC_CHECKPOINT`, `subagents._connect` — must still find it here, even though
# nothing in this file's own body uses them.
from core.agent.subagents._shared import (  # noqa: F401
    SLICE_S, REPORT_CAP_TOKENS, _CHARS_PER_TOKEN, DEFER_CAP_S, _DEFER_POLL_S,
    _BUSY_TIMEOUT_S, _ANSWER_GRACE_MS, _CATCH_UP_MS, _FOLLOWER_PATIENCE_S, NO_THREAD_SOURCES,
    SPEC_CHECKPOINT, NOTE, BRIEF_FRAME, _at_the_limit, _children, _db_path_of, _connect,
    _start_on_this_process, _deliver_from_the_row, kept_scope, spec_payload,
)
from core.agent.subagents.delivery import (
    foreground_busy, report_text, deliver_leg, finish_here, report_a_refusal,
    _deliver_now,  # noqa: F401 -- re-exported, tests reach it here
)
from core.agent.subagents.follower import follow_in_the_room, on_door_boot
from core.agent.subagents.legs import (
    LegWaits, resumed_leg, resume_in_the_background, background_line,
    _RESUMING,  # noqa: F401 -- re-exported, tests reach it here
)
from core.agent.subagents.heavy import heavy
from core.agent.subagents.join import answer as join_answer
from core.agent.subagents.join import answer_with_reports as join_answer_with_reports
from core.agent.subagents.retry import (
    create_escalation_row, escalated_to, escalate_if_stuck,
    _stuck_line_beside_the_report,  # noqa: F401 -- re-exported, tests reach it here
)
from core.agent.subagents.slots import SubagentSlots, SLOTS, begin, workdir_name, lineage_of, \
    release_grants_of
from core.agent.subagents.spawn import SubagentSpec, is_task_run, offered, as_parent, parent_request, \
    request_for, spawn

__all__ = ["KIND", "HEAVY_TOOL", "MAX_DEPTH", "SLOTS", "SpawnRefused", "SubagentSlots",
           "create_row", "begin", "deliver_leg", "report_text", "finish_here", "report_a_refusal",
           "follow_in_the_room", "on_door_boot", "foreground_busy", "workdir_name",
           "schema_ready", "SCHEMA_VERSION", "SubagentSpec", "WITHHELD", "TASK_MAKING", "FOREGROUND_ONLY",
           "spawn_limit", "join_answer", "join_answer_with_reports", "CAPS", "WAIT_BUDGET_S", "offered", "is_task_run", "spawn", "heavy", "request_for",
           "as_parent", "parent_request", "LegWaits", "resumed_leg",
           "resume_in_the_background", "background_line", "is_subagent",
           "create_escalation_row", "escalated_to", "escalate_if_stuck", "parent_of",
           "lineage_of", "release_grants_of"]
