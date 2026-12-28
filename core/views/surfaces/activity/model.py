"""The feed's own shapes: an `Item`, the act it wants (`Next`), and the order to read them in.

Nothing here touches a database — every field is composed by the readers in `.counts`,
`.queue` and `.operations` from rows they already fetched.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass

from core.types import now_ms

__all__ = ["Item", "Next", "STATE_ORDER"]

# The order a human should read them in. Not chronological, and not by kind: things that
# are BLOCKED ON YOU come first, because the entire point of a pause is that a person
# sees it. `stalled` outranks `running` for the same reason — a run that stopped emitting
# is a question, and a run that is emitting is just work. `failed` outranks everything:
# a user could click Promote repeatedly because each failure vanished on ending —
# a failure nobody has acknowledged is the single most important row on the panel.
# `done` is dead last and never counted in needs_you: a receipt is news, not work, and
# news must never outrank a question.
STATE_ORDER = ("failed", "waiting", "unapplied", "stalled", "running", "queued",
               "proposed", "done")
RANK = {state: i for i, state in enumerate(STATE_ORDER)}

# A failed operation stays on the panel until dismissed, but not forever: after a week an
# unacknowledged failure is stale news, and a panel that hoards history stops being read.
# Shared between `.counts` (the badge) and `.operations` (`_failed`, the rows it counts) —
# one window, read twice, so the two never disagree about what "recent" means.
FAILED_WINDOW_MS = 7 * 24 * 3600 * 1000


@dataclass
class Next:
    """The act. `href` navigates; `command` is the honest fallback when no button exists
    yet — printed, never executed on the owner's behalf."""

    label: str
    href: str | None = None
    command: str | None = None
    method: str | None = None       # POST target for a one-tap button
    endpoint: str | None = None


@dataclass
class Item:
    kind: str                        # run | job | operation | approval | proposal
    id: str                          # "run:<trace_id>" — stable across refreshes
    state: str                       # one of STATE_ORDER
    title: str
    since_ms: int
    detail: str = ""
    ns: str | None = None
    trace_id: str | None = None
    href: str | None = None
    next: Next | None = None
    secondary: Next | None = None    # the quieter exit — Dismiss, beside the main act
    progress: dict | None = None     # {done, total, fraction, phase} for operations
    report_id: int | None = None     # operation whose detail holds a readable report
    #: What the machine actually said, when `detail` is a translation of it. Set ONLY when
    #: something was translated: if the note was not recognised then `detail` already IS the
    #: raw text and a second copy of it behind a fold would be a fold that opens onto the
    #: line above. A classifier that swallows what it did not understand is one nobody can
    #: debug, so the evidence is always reachable — demoted, never deleted.
    raw: str | None = None
    #: The approvals contract fields, forwarded VERBATIM from `pending_approvals()`'s own
    #: row rather than re-derived — the feed card is the SAME pause the queue and chat
    #: render, and a card built by re-parsing `title` (this module's own old shape) is a
    #: card that can say something the row it came from does not. `None` on every non-
    #: approval item; `.queue._approvals` is the only source that ever sets them.
    sentence: str | None = None
    sentence_source: str | None = None
    risk: str | None = None
    input_digest: str | None = None
    preview: dict | None = None
    requested_at: int | None = None
    tool: str | None = None

    def to_dict(self) -> dict:
        out = asdict(self)
        out["age_ms"] = max(0, now_ms() - self.since_ms)
        return out


#: Emphasis wrappers a run's OUTPUT may legitimately carry — chat renders markdown — and that
#: an activity line may not, because the surfaces reading `detail` print it as text.
_EMPHASIS = (
    (re.compile(r"_\((.*?)\)_", re.S), r"(\1)"),   # the failure explanation's own shape
    (re.compile(r"\*\*(.+?)\*\*", re.S), r"\1"),
    (re.compile(r"(?<![\w\\])_([^_\n]+)_(?!\w)"), r"\1"),
)


def _line(text: str | None) -> str:
    """A run's output, reduced to something a plain-text field can show.

    `core/agent/loop/run.py` appends a failing run's explanation as `_(…)_`, which is right for chat and
    wrong here: the home screen prints `detail` inside a `<p>`, so the sentence rewritten
    for the owner arrived on their screen wrapped in visible underscores. Three such cards were
    on screen at once and every test passed — the string was correct, the field was populated,
    and only pixels showed that the reader does not speak markdown.

    Flattened HERE rather than in the card, because `detail` has several consumers and the
    fact worth encoding once is "this field is a line, not a document". Deliberately narrow:
    emphasis only. Backticks stay, since a command name in a failure line is information, and
    a general markdown-to-text pass would be a renderer living in the wrong module.
    """
    clean = text or ""
    for pattern, replacement in _EMPHASIS:
        clean = pattern.sub(replacement, clean)
    return " ".join(clean.split())


def _title(text: str | None, fallback: str = "(untitled)") -> str:
    """Truncated server-side, deliberately.

    A 40 kB pasted prompt is a legitimate `runs.task`, and the live stream sends this
    payload twice a second. Trimming in CSS would mean shipping the whole thing to the
    browser to hide it — the cost is in the wire, not the pixels.
    """
    clean = " ".join((text or "").split())
    if not clean:
        return fallback
    return clean if len(clean) <= 120 else clean[:117] + "…"
