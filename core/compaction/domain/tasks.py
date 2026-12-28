"""The background tasks a checkpoint stands in for, each under the owner's message whose turn started it, so a summarised chat still says which turn asked for which task and how
each ended. Written by code beside the model's words, as the list of stored outputs is (`refs`), and carried through every later pass: a summariser folded two turns' tasks into
one line, and the next turn answered "what did the 3 subagents check" with the other turn's two."""

from __future__ import annotations

import json
import re
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from core.compaction.domain import anchors, checkpoint
from core.compaction.domain.units import Msg
from core.types import REPORT_CALL

__all__ = ["HEADING", "SPAWN", "JOIN", "REPORT", "listed", "build", "without_heading", "ending"]

HEADING = "Background tasks, each under the message that started it:"
#: The call that starts a task, and the two results that say how one ended: `join`'s, a block per task under its id, and the report the thread replays after the answer
#: (`core.sessions.compacthistory.REPORT_TOOL`), named by its title.
SPAWN, JOIN, REPORT = "spawn", "join", REPORT_CALL
#: A report's first line as `core.agent.subagents.delivery.report_text` and `core.agent.subagents.join` write it: the task's title and how it ended. The first such line of a report is its own;
#: one further down is the task's words.
_ENDED = re.compile(r"^Background · (?P<title>[^\n]+?) · (?P<status>[^\n·]+?)\.?$", re.MULTILINE)
#: Where a task's block starts in a `join` result: its id alone on a line, in brackets.
_BLOCK = re.compile(r"^\[(?P<id>[0-9a-f]{8,64})\]$", re.MULTILINE)
#: What the harness puts in brackets in front of the owner's words sent while the run worked (`core.agent.messages.steer_message`): such a message belongs to the turn it
#: arrived in, so a task started after it stays under the message that started the run.
_HARNESS = re.compile(r"^\(The user sent th(?:is|ese) while you were (?:working\.|writing the answer above,)[^()\n]*\)\s*")
_LINE = re.compile(r'^- ".*": .+$', re.MULTILINE)
_ASK_CHARS, _TITLE_CHARS, _LINE_CHARS = 120, 60, 400
_MORE = "({} earlier are not listed.)"


@dataclass
class _Task:
    id: str
    title: str
    status: str = ""


@dataclass
class _Turn:
    at: int
    ask: str
    tasks: list[_Task] = field(default_factory=list)


def _same(text: str) -> str:
    return text


def _one_line(text: str, chars: int) -> str:
    flat = " ".join(text.split())
    return flat if len(flat) <= chars else flat[: chars - 1] + "…"


def without_heading(words: str) -> str:
    """`words` (what the summariser wrote) with the list's heading taken out: a heading the model copied would be read next pass as the list (`listed`)."""
    return words.replace(HEADING, "")


def listed(text: str) -> list[str]:
    """The lines a checkpoint's own list holds, oldest first: what follows the LAST heading, so a line the model copied into its words above it is not read as the list."""
    _, found, after = text.rpartition(HEADING)
    return [m.group(0) for m in _LINE.finditer(after)] if found else []


def _started(content: str) -> tuple[str, str] | None:
    """`(id, title)` of the task a `spawn` result names, or None for a refusal or a text that is not one."""
    at = content.find("{")
    try:
        answer, _ = json.JSONDecoder().raw_decode(content, at) if at >= 0 else (None, 0)
    except ValueError:
        return None
    if not isinstance(answer, dict) or not isinstance(answer.get("subagent"), str) or not answer["subagent"]:
        return None
    return str(answer["subagent"]), str(answer.get("title") or "a background task")


def _endings(content: str, name: str) -> list[tuple[str, str, str]]:
    """`(id, title, status)` for each task a `join` or report result says has ended (`id` is "" for a report, which names its task by title)."""
    if name == REPORT:
        found = _ENDED.search(content)
        return [("", found["title"], found["status"])] if found else []
    blocks = list(_BLOCK.finditer(content))
    out = []
    for block, after in zip(blocks, [*blocks[1:], None], strict=True):
        found = _ENDED.search(content, block.end(), after.start() if after is not None else len(content))
        if found:
            out.append((block["id"], found["title"], found["status"]))
    return out


def ending(content: str) -> str:
    """The line of a report that names its task and how it ended, or ""."""
    found = _ENDED.search(content)
    return found.group(0) if found else ""


def _turns(folded: Sequence[Msg]) -> list[_Turn]:
    """The owner's messages in `folded` whose turns started a task, oldest first, each with its tasks and how each ended."""
    turns: list[_Turn] = []
    ask, asked_at = "", -1
    spawns: set[str] = set()
    for at, message in enumerate(folded):
        content = message.get("content")
        text = content if isinstance(content, str) else ""
        role = message.get("role")
        if role == "user" and not checkpoint.is_summary(message) and (asked_at < 0 or not _HARNESS.match(text)):
            ask, asked_at = _one_line(_HARNESS.sub("", text), _ASK_CHARS), at   # a message sent while the run worked joins its turn
        elif role == "assistant":
            spawns.update(str((c or {}).get("id") or "") for c in message.get("tool_calls") or [] if ((c or {}).get("function") or {}).get("name") == SPAWN)
        elif role == "tool" and str(message.get("tool_call_id") or "") in spawns and (started := _started(text)) is not None:
            if not turns or turns[-1].at != asked_at:
                turns.append(_Turn(asked_at, ask))
            turns[-1].tasks.append(_Task(started[0], _one_line(started[1], _TITLE_CHARS)))
        elif role == "tool" and str(message.get("name") or "") in (JOIN, REPORT):
            every = [task for turn in turns for task in turn.tasks]
            for task_id, title, status in _endings(text, str(message.get("name"))):
                named = _one_line(title, _TITLE_CHARS)
                task = next((t for t in reversed(every) if (t.id == task_id if task_id else t.title == named)), None)
                if task is not None:
                    task.status = _one_line(status, _TITLE_CHARS)
    return turns


def build(folded: Sequence[Msg], *, max_chars: int, redact: Callable[[str], str] = _same) -> str:
    """The list for what a pass folds, '' when no task was started in it: the lists of the checkpoints in `folded` (an earlier pass's), then one line per owner's message whose turn
    started a task, oldest first. WITHIN `max_chars` THE NEWEST STAY, and the line after the heading says how many were left out. Every line passes `redact` and then has any bare
    token taken out, a carried one again, because it is text a model may have handed back."""
    def scrub(text: str) -> str:
        return _one_line(anchors.without_bare_secrets(redact(text)), _LINE_CHARS)

    lines = [scrub(line) for message in folded if checkpoint.is_summary(message) for line in listed(str(message.get("content") or ""))]
    for turn in _turns(folded):
        said = turn.ask.replace('"', "'")
        lines.append(scrub(f'- "{said}": ' + "; ".join(f"{task.title} ({task.status})" if task.status else task.title for task in turn.tasks)))
    kept: list[str] = []
    room = max_chars - len(HEADING) - len(_MORE.format(len(lines))) - 2
    for line in reversed(lines):
        if len(line) + 1 > room:
            break
        kept.insert(0, line)
        room -= len(line) + 1
    if not kept:
        return ""
    more = [_MORE.format(len(lines) - len(kept))] if len(kept) < len(lines) else []
    return "\n".join([HEADING, *more, *kept])
