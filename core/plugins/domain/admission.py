"""Which of a plugin's hosts the sentinel does not admit, read by the console so cards and pages can say so.

The sentinel decides (`host_not_admitted`); this changes nothing and never adds hosts to the allowlist (the agent's
`web_fetch` reach). A package's hosts are admitted by its tap for its room alone, so never unadmitted here. The rule is
`egress.HostAllowed`: an exact entry or a `.suffix` entry, lower case, no trailing dot (`test_admission.py`).
"""

from __future__ import annotations

from collections.abc import Collection, Iterable

from core.plugins.domain.origin import of

__all__ = ["unadmitted"]


def _plain(name: str) -> str:
    """Lower case, and one trailing dot dropped unless it is all there is (`trimRootDot`)."""
    name = name.lower()
    return name[:-1] if len(name) > 1 and name.endswith(".") else name


def _admits(host: str, allowlist: Collection[str]) -> bool:
    host = _plain(host)
    for entry in map(_plain, allowlist):
        if (host.endswith(entry) if entry.startswith(".") else host == entry):
            return True
    return False


def unadmitted(hosts: Iterable[str], allowlist: Collection[str], origin: str | None = None) -> tuple[str, ...]:
    """The `hosts` no `allowlist` entry admits, in order; an empty list admits nothing; a package has none."""
    if origin and (where := of(origin)) is not None and where.package:
        return ()
    return tuple(host for host in hosts if not _admits(host, allowlist))
