"""Reporting a runner reply to the gateway's own ledger — the other half of an exec ticket.

Its own module because its failure rule is its own: nothing it hears back is read, and no
failure raises. The body is `sentinel_wire.ExecOutcomeRequest`, sent over
`gateway_client._call`, the one round trip to the sentinel.
"""

from __future__ import annotations

import logging

from core.security import gateway_client
from core.security import sentinel_wire as wire

__all__ = ["report_exec_outcome"]


def report_exec_outcome(
    *,
    trace_id: str,
    span_id: str,
    status: str,
    nonce: str = "",
    exit_code: int | None = None,
    bytes_out: int = 0,
    duration_ms: int = 0,
    reason: str = "",
    timeout_s: float = 5.0,
) -> None:
    """Tell the gateway what a runner reply said — the other half of an exec ticket, and the
    only way the fact reaches the ledger at all: the runner holds no network to report with,
    so this process relays exactly what it was told, verbatim.

    BEST-EFFORT, AND NEVER RAISES. The command's own result is what the model is waiting on;
    a report that cannot be sent is logged here and nowhere else, because blocking the turn
    on it would make the audit trail a dependency of the turn succeeding, which is backwards —
    the trail describes what happened, it does not gate it.

    `nonce` is empty on a refusal (the runner's own reply never returns one for a ticket it
    would not run) and present on every attempt it verified, whatever the command then did;
    the gateway reads its absence as the signal to record `runner-refused-unsigned` instead
    of `runner-exec`.
    """
    body = wire.ExecOutcomeRequest(
        trace_id=trace_id, span_id=span_id, status=status, nonce=nonce or None, exit=exit_code,
        bytes_out=bytes_out or None, duration_ms=duration_ms or None, reason=reason or None)
    try:
        # The turn-bound bearer, like /authorize and /execute.
        answered, _ = gateway_client._call("/exec/outcome", wire.encode(body), timeout_s,
                                               bearer=gateway_client._bearer())
        why = "" if 200 <= answered < 300 else f"the gateway answered HTTP {answered}"
    except Exception as exc:                                              # noqa: BLE001
        why = str(exc)
    if why:
        # EVERY FAILURE TO REACH OR BE ANSWERED BY THE GATEWAY, folded into one log line —
        # a connection refused, a timeout, a non-2xx status. None of them may raise past
        # here; see the docstring's own argument for why.
        logging.getLogger(__name__).warning(
            "an exec outcome for trace %s span %s could not be reported: %s",
            trace_id, span_id, why)
