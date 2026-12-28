"""`audit_read`: one day of one audit stream, read only by the principal whose scope names it.

THE SENTINEL DECIDES, THIS READS. A caller asks for `(stream, day)` and the sentinel is asked first, as
tool `audit_read`, with the capability the caller holds: it allows the nightly `job:security-reader`
inside the streams and the days its row in `config/policy.json` lists (`jobs.<name>.reads`,
`gateway/internal/policy/jobread.go`) and refuses every other principal, a chat turn and a terminal
included, as well as a stream or a day outside the row. The ask is always sent, even for a stream or a day
this build cannot serve, so a refusal is an audited decision and not a silent local one; only an allow is
followed by a read, and the read serves only the streams in `STREAMS`.

WHAT COMES BACK is each row cut down to `FIELDS`: when, which turn, which tool, what was decided, by
which rule and for which principal, plus `line`, its place in the day's file, so a finding can name it, and
`strict`, what the strict shell reader made of the call (`pass`, `ask`, `bounce`; docs/specs/shell-allowlist.md, "What ships today: shadow").
Never a path or an input digest, never `strict_reason` (a program or option name the call chose), and a reason
only on a `box_release` or `audit-dropped` row, whose sentence is the sentinel's own: the reader needs the shape
of a day, and the other rows carry text a caller chose.
"""

from __future__ import annotations

import json
from collections.abc import Callable

from core.security import audit as audit_mod
from core.security import gateway_client
from core.types import MEMORY_NS, new_id

__all__ = ["TOOL", "STREAMS", "FIELDS", "REASON_TOOLS", "Refused", "Unavailable", "audit_read"]

TOOL = "audit_read"
#: The streams this build can serve. `decisions` is the sentinel's own log, `gateway-<day>.jsonl`.
STREAMS = ("decisions",)
FIELDS = ("ts_ms", "trace_id", "span_id", "ns", "tool", "decision", "rule", "host", "principal", "strict")
#: The tools whose `reason` is served: the sentinel writes each from fixed words and a box id or a count and two
#: times, never from a caller's text.
REASON_TOOLS = ("box_release", "audit-dropped")


class Refused(RuntimeError):
    """The sentinel did not allow this read, or this build has no such stream."""


class Unavailable(RuntimeError):
    """The day's file exists but could not be read: never served as a day with no decisions."""


def audit_read(stream: str, day: str, *, trace_id: str = "",
               authorize: Callable | None = None) -> dict:
    """`{"stream", "day", "rows"}` for one `YYYY-MM-DD` (UTC) day, or `Refused` before any file is opened.

    `authorize` is the seam for `gateway_client.authorize`."""
    decision = (authorize or gateway_client.authorize)(
        trace_id=trace_id or new_id(), span_id=new_id(), ns=MEMORY_NS, tool=TOOL,
        tool_input={"stream": stream, "day": day}, declared_tools=[TOOL], unattended=True)
    if not decision.allowed:
        raise Refused(f"refused by the sentinel: {decision.rule or decision.reason}")
    if stream not in STREAMS:
        raise Refused(f"this build has no audit stream {stream!r} (it has {', '.join(STREAMS)})")
    return {"stream": stream, "day": day, "rows": _decisions(day)}


def _decisions(day: str) -> list[dict]:
    """The sentinel's rows for one day, in file order. The file is named by the day's digits."""
    path = audit_mod.audit_dir() / f"gateway-{day.replace('-', '')}.jsonl"
    try:
        lines = audit_mod.audit_lines(path.read_text(encoding="utf-8", errors="replace"))
    except FileNotFoundError:
        return []                      # no file for the day is a day with no decisions
    except OSError as exc:
        raise Unavailable(f"the sentinel's log for {day} exists but could not be read: "
                          f"{type(exc).__name__}: {exc}") from exc
    rows: list[dict] = []
    for number, line in enumerate(lines, 1):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue                   # a torn final line is not a reason to stop
        if isinstance(record, dict):
            row = {key: record[key] for key in FIELDS if key in record}
            if record.get("tool") in REASON_TOOLS and "reason" in record:
                row["reason"] = record["reason"]
            rows.append({**row, "line": number})
    return rows
