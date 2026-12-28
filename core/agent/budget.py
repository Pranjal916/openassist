"""The run's budget in units, and how a run ends on it: a notice at 80%, then a wrap-up at 100%, not a hard stop.

A unit is `tokens out + fresh input + 0.1 x cached read` (`units_of`). At 80% the model is told once, as the
system's own call (never a user row). At 100% tool calls are not run and one more call, always allowed,
says what is done and left. Past 120% after it, a run that is not an answer stops (`budget_exceeded`).
"""

from __future__ import annotations

import json
from collections.abc import Sequence

from core.types import CONTEXT_CALL

__all__ = ["NOTICE_AT", "WRAP_AT", "STOP_AT", "CALL", "NOT_RUN", "STEPS_NOT_RUN", "stage", "notice", "wrap_up", "steps_wrap", "calls_wrap", "exchange"]

NOTICE_AT, WRAP_AT, STOP_AT = 0.8, 1.0, 1.2
#: The system's call name, never dispatched; written as text in the Messages dialect, so no unbegun `tool_use` is sent.
CALL = CONTEXT_CALL
NOT_RUN = "Not run: the run's budget is spent. Say what is done and what is left."

_NOTICE = ("Budget notice: {percent}% of this run's budget is used. Finish what matters most, and do not start long new work; if it will not fit, say what is left "
           "and let the user decide.")
_WRAP = "Budget spent: no more tool calls will run. Say what is done and what is left, in plain words, and stop."
_STEPS = ("Step limit: this turn has made {limit} tool calls, the most one turn makes, and no more will run in it. Say in plain words what is done, what is left "
          "and what you would do next, then stop: the user can press Continue to carry on from here.")
_CALLS = "Call limit: this is the last of the {limit} model calls this run may make, and no tool you ask for now will run. Answer with what you found, and say what is left."
#: What a call the step limit did not run is told.
STEPS_NOT_RUN = "Not run: this turn reached its step limit. Say what is done and what is left."


def stage(spent: int, cap: int) -> str:
    """`ok`, `notice` (80%), `wrap` (100%) or `stop` (120%) for `spent` units against `cap`."""
    if cap <= 0:
        return "ok"
    share = spent / cap
    return "stop" if share >= STOP_AT else "wrap" if share >= WRAP_AT else "notice" if share >= NOTICE_AT else "ok"


def notice(spent: int, cap: int) -> str:
    return _NOTICE.format(percent=min(int(spent * 100 / max(cap, 1)), 100))


def wrap_up() -> str:
    return _WRAP


def steps_wrap(limit: int) -> str:
    return _STEPS.format(limit=limit)


def calls_wrap(limit: int) -> str:
    return _CALLS.format(limit=limit)


def exchange(call_id: str, text: str, *, tasks: Sequence[str] = ()) -> list[dict]:
    """The system's line as a call and its answer; `tasks` ride in the arguments so a resume reads them (`followup.handed_in`)."""
    args = json.dumps({"tasks": list(tasks)}) if tasks else "{}"
    return [{"role": "assistant", "content": "", "tool_calls": [{"id": call_id, "type": "function", "function": {"name": CALL, "arguments": args}}]},
            {"role": "tool", "tool_call_id": call_id, "name": CALL, "content": text}]
