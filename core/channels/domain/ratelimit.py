"""How long a rate-limited send may be waited out before it is retried: in all at most `MAX_WAIT_S`, then the failure is reported and
nothing sleeps on. A platform that asks for a longer wait is not obeyed inline; that is how one slow route froze all of a gateway's
inbound in another product.
"""

from __future__ import annotations

from core.channels.domain.outbound import ErrorKind, Sent

__all__ = ["DEFAULT_WAIT_S", "MAX_WAIT_S", "MIN_WAIT_S", "wait_for"]

MAX_WAIT_S = 60.0
#: A rate limit that names no wait.
DEFAULT_WAIT_S = 1.0
#: The least a rate limit is waited out, whatever it names: at most MAX_WAIT_S / MIN_WAIT_S retries in all.
MIN_WAIT_S = 0.5


def wait_for(sent: Sent, waited_s: float) -> float | None:
    """The wait before a retry, or None: the send did not hit a limit, or waiting would pass `MAX_WAIT_S` in all."""
    if sent.error_kind is not ErrorKind.RATE_LIMITED:
        return None
    wait = sent.retry_after_s if sent.retry_after_s is not None else DEFAULT_WAIT_S
    if 0 <= wait < MIN_WAIT_S:      # a zero or tiny wait, retried at once, would barely add up to MAX_WAIT_S and spin the send
        wait = MIN_WAIT_S
    if wait < 0 or waited_s + wait > MAX_WAIT_S:
        return None
    return wait
