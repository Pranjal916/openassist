"""Why a watch read failed, as one word a page can say plainly (`frontend/src/surfaces/spaces/words.ts`).

`Result.error` is the record and never what the owner reads (except a room's start `reason`). Causes in order
of what the owner can fix: sign-in, refused token, room start, timeout, host unreachable or untrusted, else
`other`. Patterns are what `core.tools.mcp_session`, `core.tools.watchread` and common servers write;
`tests/spaces/test_failure.py` pins each to a real run.
"""

from __future__ import annotations

import re

__all__ = ["NOT_STARTED", "OTHER", "REFUSED", "SIGNED_OUT", "SLOW", "UNREACHABLE", "WHY", "reason", "why"]

SIGNED_OUT, REFUSED, NOT_STARTED, SLOW, UNREACHABLE, OTHER = "signed_out", "refused", "not_started", "slow", "unreachable", "other"
WHY = (SIGNED_OUT, REFUSED, NOT_STARTED, SLOW, UNREACHABLE, OTHER)

_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    (SIGNED_OUT, re.compile(r"secret \S+ is not held|not signed in|sign-in is missing", re.IGNORECASE)),
    (REFUSED, re.compile(r"\b40[13]\b|bad credentials|unauthori[sz]ed|forbidden|refused the token|sign-in is no longer good|token (?:expired|revoked)", re.IGNORECASE)),
    (NOT_STARTED, re.compile(r"room could not be started|room was not started|is not running|rooms broker could not be reached|is off:", re.IGNORECASE)),
    (SLOW, re.compile(r"took too long|timed out|time ?out|did not answer in time", re.IGNORECASE)),
    # The plugin could not reach or trust its host. Certificate codes are Node's capitals
    # (`CERT_HAS_EXPIRED`).
    (UNREACHABLE, re.compile(r"(?i:fetch failed|could not be reached|\bE(?:CONNREFUSED|CONNRESET|NOTFOUND|HOSTUNREACH|NETUNREACH)\b|unable to verify|certificate verify failed|self[- ]signed)"
                             r"|\b(?:[A-Z]+_)*(?:CERT|CERTIFICATE)(?:_[A-Z]+)*\b|\bUNABLE_TO_VERIFY[A-Z_]*\b")),
)


#: A 403 a service sends for too many calls (GitHub's `API rate limit exceeded`) is not a refused key: the same key works once the limit resets, so it is never `refused`.
_RATE_LIMITED = re.compile(r"rate[ -]?limit", re.IGNORECASE)


def why(error: str) -> str:
    """The cause of a failed read named by `error`, one of `WHY`."""
    for word, pattern in _PATTERNS:
        if pattern.search(error) and not (word == REFUSED and _RATE_LIMITED.search(error)):
            return word
    return OTHER


#: The sentence `core.tools.mcp_session` writes, from its start: `<plugin>: its room could not be started: <the broker's words>`. The same words anywhere else in a record are a plugin's own.
_STARTED = re.compile(r"[a-z0-9][a-z0-9-]{0,63}: its room could not be started: (.+)", re.DOTALL)
#: One line of the broker's words is as much as a tile has room for.
_REASON_MAX = 300


def reason(error: str) -> str:
    """The broker's own words for a room that would not start, which are the owner's to read (`RoomsError.msg`) and are what the plugin's page shows for its last refusal: one line, cut.
    Empty for any other failure, whose sentence is a record the page does not print, and for a sign-in that is not there, which has its own sentence and its own tap."""
    found = _STARTED.match(error) if why(error) == NOT_STARTED else None
    lines = found[1].strip().splitlines() if found else []
    return lines[0][:_REASON_MAX] if lines else ""
