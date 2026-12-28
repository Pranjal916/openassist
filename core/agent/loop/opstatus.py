"""The map from what a run decided to what its operation row says, and the reason a non-`ok` ending
always carries."""

from __future__ import annotations


# `runs.status` is what the run decided; `operations.status` whether the work finished. A pause finished
# its work, so it is not a failure on the dashboard.
_OPERATION_STATUS = {
    "ok": "ok", "dry_run": "ok", "needs_approval": "ok",
    "refused": "refused", "cancelled": "refused",
}


def operation_status(status: str) -> str:
    """The map above on the base of a composite status (`partition(":")`), so `ok:rate_limited` is not `failed`."""
    base = status.partition(":")[0]
    return _OPERATION_STATUS.get(base, "failed")


def with_a_reason(status: str, detail: dict) -> dict:
    """Guarantee `error` (the status) and `detail` (the run's sentence, cut to 2000) on any non-`ok` ending.

    A decided ending would otherwise carry no explanation; neither overwrites a caller's own key.
    """
    if not isinstance(detail, dict):
        return detail
    out = dict(detail)
    out.setdefault("error", status)
    said = out.get("detail") or out.get("output") or ""
    if said:
        out.setdefault("detail", str(said)[:2000])
    return out
