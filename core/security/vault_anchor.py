"""The vault custody trail's external anchor: its length and head, kept in `anchor.json` on the console's own
volume, so a trail cut short is reported by something the vault's volume cannot edit.

The trail (`/secrets/vault.jsonl`) is hash-chained, which names an edited or removed middle line but not a
removed TAIL: what is left is still a consistent chain, and nothing outside `/secrets` remembered where it
ended. `fold` is that memory. On every ledger fold (`audit.ingest`) the console asks hostd for the trail's
`{lines, head}` over its full bearer (`GET /v1/vault/trail`, `hostd/server.py`) and files them under `KEY` in the same
anchor file the gateway ledger's heads live in, together with the hash of the last line it anchored. The next
fold asks hostd for that line's hash again: fewer lines than were anchored is a `truncated` finding, the same
number of lines or more with a different hash at the anchored line is `rewritten`, and either is carried by
`ledger_anchor.carried_findings` into `audit.verify_chain` (the daily check, the health field, the ntfy alert)
until `make reset` drops the anchor volume. A finding is never blessed by a later fold (`ledger_anchor.stamp`).

HOSTD NOT ANSWERING IS NOT A FINDING. The fold leaves the anchor as it was and says nothing: a stopped vault
is a different, louder fact, and a check that raised a break for it would train the owner to ignore breaks.
No bearer in this process, no `agent.vault_trail_fetch_secs_max` in the policy file, or a hostd that predates
the field, are the same silence.
"""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from core.clients import hostd as hostd_client
from core.security import ledger_anchor
from core.security import rails as rails_mod

__all__ = ["KEY", "TIMEOUT_BOUND", "fold", "state"]

#: The entry's key in `anchor.json`. Not a path, so it cannot collide with a ledger file's entry.
KEY = ledger_anchor.VAULT_TRAIL_KEY
TIMEOUT_BOUND = "vault_trail_fetch_secs_max"


def fold(anchors: dict[str, dict], fetch: Callable | None = None) -> None:
    """File hostd's current `{lines, head}` for the trail into `anchors`, in place, or a finding."""
    prior = anchors.get(KEY) or {}
    if prior.get("broken"):
        return
    bound = rails_mod.agent_optional_positive_int(TIMEOUT_BOUND)
    if bound is None:
        return
    anchored = int(prior.get("lines_read") or 0)
    try:
        report = (fetch or hostd_client.vault_trail)(anchored, timeout=float(bound))
        lines, head, at_hash = int(report["lines"]), str(report["head"]), report.get("at_hash")
    except (hostd_client.HostdUnavailable, hostd_client.HostdRefused, TypeError, KeyError, ValueError):
        return
    if lines < anchored:
        ledger_anchor.stamp(anchors, Path(KEY), lines, head, break_at=lines + 1, break_kind="truncated")
    elif anchored and at_hash != prior.get("head_hash"):
        ledger_anchor.stamp(anchors, Path(KEY), lines, head, break_at=anchored, break_kind="rewritten")
    else:
        ledger_anchor.stamp(anchors, Path(KEY), lines, head)


def state(directory: Path) -> dict:
    """What the anchor says about the trail, for the Vault screen: `{state, lines, findings}`.

    `anchored` when an earlier fold filed the trail's length and head, `unanchored` when none has (a fresh install, no
    bearer, a policy file without the bound), `broken` when a fold caught a cut or rewritten trail (the finding is
    carried in words) and `unreadable` when `anchor.json` is there and will not parse. Read-only: it files nothing.
    """
    try:
        anchors = ledger_anchor.read_anchors(directory)
    except ledger_anchor.AnchorUnreadable as exc:
        return {"state": "unreadable", "lines": 0,
                "findings": [f"{ledger_anchor.ANCHOR_BASENAME} is present but unreadable ({exc})"]}
    entry = anchors.get(KEY)
    if not isinstance(entry, dict):
        return {"state": "unanchored", "lines": 0, "findings": []}
    findings = ledger_anchor.carried_findings({KEY: entry})
    return {"state": "broken" if findings else "anchored", "lines": int(entry.get("lines_read") or 0),
            "findings": findings}
