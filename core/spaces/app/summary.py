"""What a space says of itself in numbers: the one place that counts them, so Today, the Spaces card and the
page agree.

It reads `app/blocks.view`'s answer, as the page draws it: hidden blocks, blocks whose plugin is missing
(named in `unfed` instead) and unbuilt waiting blocks are not counted. An alert is a failed or stale block.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Collection
from typing import Any

__all__ = ["latest_says", "summarise"]

#: The longest a space's status line may be, so one rule's paragraph never becomes a row.
SAYS_MAX = 100
#: The states a counted block may be in, in the order the line says them.
STATES = ("ready", "stale", "failed", "waiting", "off")


def summarise(body: dict[str, Any], hidden: Collection[str] = ()) -> dict[str, Any]:
    """`{widgets, states, alerts, says, unfed}` for one space, from `GET /spaces/{name}/blocks` and the hidden
    blocks. `states` omits empty states; `says` is the newest read's first line or None."""
    watch = {str(rule.get("id")): rule for rule in body.get("watch") or []}
    missing = set(body.get("missing") or ())
    feeds = body.get("feeds") or {}
    drawn = [block for block in body.get("blocks") or [] if "waits" not in block and block.get("id") not in hidden]
    unfed = sorted({str(rule["plugin"]) for block in drawn if (rule := watch.get(str(block.get("from")))) and rule.get("plugin") in missing})
    fed = [block for block in drawn if not ((rule := watch.get(str(block.get("from")))) and rule.get("plugin") in missing)]

    def state(block: dict[str, Any]) -> str | None:
        if "from" in block:
            return (watch.get(str(block["from"])) or {}).get("state")
        return (feeds.get(block.get("id")) or {}).get("state") if "feed" in block else None

    counted = Counter(s for s in map(state, fed) if s in STATES)
    return {"widgets": len(fed), "states": {name: counted[name] for name in STATES if counted[name]},
            "alerts": counted["stale"] + counted["failed"], "says": latest_says(list(watch.values())), "unfed": unfed}


def latest_says(rules: list[dict[str, Any]]) -> str | None:
    """The first line of the newest successful watch read that answered in words (`data.text`). A read that answered in fields has no sentence to quote, a failed or stale one
    is not news, and a space with none says its counts instead."""
    fresh = sorted((r for r in rules if r.get("state") == "ready" and r.get("at") is not None), key=lambda r: r["at"], reverse=True)
    for rule in fresh:
        text = (rule.get("data") or {}).get("text")
        line = next((one for one in map(_unmarked, text.split("\n")) if one), None) if isinstance(text, str) else None
        if line:
            return line if len(line) <= SAYS_MAX else line[:SAYS_MAX - 1] + "…"
    return None


_LEAD = re.compile(r"^\s*(?:#{1,6}\s+|[-*]\s+|\d+\.\s+|>\s*)")
_LINK = re.compile(r"\[([^\]]*)\]\([^)]*\)")
_CODE = re.compile(r"(`+)([\s\S]+?)\1")
_BOLD = re.compile(r"\*\*(?!\s)([\s\S]*?\S)\*\*")
_ITALIC = re.compile(r"\*(?!\s)([^*\n]*?[^*\s])\*")
_UNDERSCORE = re.compile(r"(?<![A-Za-z0-9_])_(?!\s)([^_\n]*?[^_\s])_(?![A-Za-z0-9_])")


def _unmarked(line: str) -> str:
    """A line of markdown as the words it says: no heading, list or quote mark in front, a link as its label, and the marks of code, bold and italic taken off the text they wrap.
    Only a pair is a mark, as the chat's renderer reads it: a lone `*` ("2 * 3 hosts") and an underscore inside a name (`read_file`) are text."""
    line = _LEAD.sub("", line, count=1)
    line = _LINK.sub(r"\1", line)
    line = _CODE.sub(r"\2", line)
    line = _BOLD.sub(r"\1", line)
    line = _ITALIC.sub(r"\1", line)
    line = _UNDERSCORE.sub(r"\1", line)
    return line.strip()
