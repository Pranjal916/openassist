"""What a read returned, told to the sentinel before the model is shown it (docs/specs/read-leak.md).

The sentinel keeps fingerprints of what a session read, so a search or URL carrying the same words is a
card; it needs the words. Notes and shell results are posted here on the loop's thread (pool threads lack
the turn's capability); plugin answers are posted in `Attached.call`.

A post that fails means the answer is not shown (`NOT_RECORDED`, `unrecorded`): an unseen read would look
clean. A failed call posts its span with no words. Web pages and searches are posted as `web` best effort
and never withheld: the sentinel only checks spawn briefs and tasks against them. The whole output is
posted, before `_inlined` cuts it.
"""

from __future__ import annotations

import dataclasses

from core.runs.record import ToolResult
from core.security import provenance
from core.security import turn as turn_mod

__all__ = ["shown"]


def shown(tool: str, span: str, result: ToolResult) -> ToolResult:
    """`result`, or the withholding sentence, once the sentinel was told what `tool` returned for `span`.

    Unposted tools, pages and searches pass through, as does any non-read (a shell command that ran is
    shown, or the model would run it again); the sentinel's wait turns an unposted one into a gap."""
    if (own := _SHOWN_BY.get(tool)) is not None:
        return own(result)
    source = turn_mod.READ_SOURCES.get(tool)
    if source is None or not span:
        return result
    if source == "web":
        if result.reason is None:
            turn_mod.read_posted(source, str(result.text or ""), span=span)
        return result
    if result.reason is not None:
        turn_mod.read_posted(source, "", span=span)
        return result
    if turn_mod.read_posted(source, str(result.text or ""), span=span) or not turn_mod.only_looks(tool):
        return result
    return dataclasses.replace(result, text=turn_mod.NOT_RECORDED, reason="unrecorded")


#: What the model reads for a join whose reports the sentinel could not be told of. A join changes nothing, so asking again is safe, and the tasks' reports still land in the chat when they are delivered.
JOIN_NOT_RECORDED = ("These reports could not be recorded with the sentinel, so they are not shown. A join changes nothing: join again if you still need them. Each task's report also lands in the chat when it is done.")


def _joined(result: ToolResult) -> ToolResult:
    """A join's result, or the withholding sentence, once the sentinel was told its reports (`provenance.joined`).

    Reports are unreceipted outside words and taint the turn; one the sentinel was not told of is not shown."""
    if result.reason is not None or not result.reports:
        return result
    if provenance.joined(result.reports) is False:
        return dataclasses.replace(result, text=JOIN_NOT_RECORDED, reason="unrecorded", reports=())
    return result


#: The tools whose answer is told to the sentinel their own way, by name.
_SHOWN_BY = {"join": _joined}
