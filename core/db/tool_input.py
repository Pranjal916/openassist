"""A tool call's own arguments, safe to keep beside its row.

Here because `core.db.events` needs it and `core.runs` sits above `core.db`; `core.runs.record` re-exports it.
"""

from __future__ import annotations

import hashlib
import json

from core.util.redact import own

__all__ = ["INPUT_CAP", "cap_input", "kept_hosts", "parsed_hosts", "redacted_tool_input", "redacted_tool_output"]

#: Arguments holding the model's own words, kept elsewhere already; named rather than inferred from length.
_PROSE_KEYS = ("text", "content", "html")

#: How much of a call's arguments the record keeps. Outputs are not capped: `recall_output` reads the rest
#: from this record, so it must never be shorter than what was returned (sources cap their own).
#:
#: Arguments and outputs both pass `redact` with this process's own bearers, so a `cat .env` or a read of
#: `/proc/1/environ` leaves no key in `tool_outputs`.
INPUT_CAP = 4096


def cap_input(text) -> str:
    """A call's recorded arguments, cut at `INPUT_CAP` with the cut said out loud."""
    text = "" if text is None else str(text)
    if len(text) <= INPUT_CAP:
        return text
    return f"{text[:INPUT_CAP]}… ({len(text) - INPUT_CAP} more characters not recorded)"


def redacted_tool_input(tool_input: dict | None) -> str:
    """A call's own arguments, safe to keep beside the row, capped at `INPUT_CAP`.

    `_PROSE_KEYS` values become `{len, sha256}`: the words already ride the record once, and the digest still
    confirms which draft. Redacted before the cap, with this process's bearers
    (`core.util.redact.own_bearers`), so a secret cannot survive in the kept prefix.
    """
    safe: dict = {}
    for key, value in (tool_input or {}).items():
        if key in _PROSE_KEYS and isinstance(value, str):
            safe[key] = {"len": len(value),
                        "sha256": hashlib.sha256(value.encode("utf-8", "surrogatepass"))
                        .hexdigest()}
        else:
            safe[key] = value
    try:
        raw = json.dumps(safe, default=str, sort_keys=True)
    except (TypeError, ValueError):
        # Unserialisable arguments must not crash the record; say so rather than lose the row.
        raw = json.dumps({"unrecorded": "arguments could not be serialised"})
    return cap_input(own(raw))


#: A call's output as kept: whole, with secrets taken out by the same `redact`. `core.db.events` writes the
#: only `tool_outputs` row, so readers never redact again. Not capped: see `INPUT_CAP`.
redacted_tool_output = own


def kept_hosts(hosts: tuple[str, ...] | None) -> str | None:
    """The hostnames a plugin call's room could reach, as `tool_outputs.hosts` keeps them (migration 122): a JSON list, `[]` for a room
    with no network, None for a call that made no claim."""
    return None if hosts is None else json.dumps(list(hosts))


def parsed_hosts(raw: str | None) -> list[str] | None:
    """`kept_hosts`' own string read back, or None for NULL and for anything that is not a list of names: a torn value loses the claim and
    never the row."""
    if raw is None:
        return None
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return None
    return parsed if isinstance(parsed, list) and all(isinstance(name, str) for name in parsed) else None

