"""The memory namespace policy (`config/workloads/memory.json`), read once, and the three questions the door asks.

This is its only reader (`tests/architecture/test_memory_policy.py`), so the policy a page shows is the one
the door applies. A path no row names is readable and not writable: reads are not walled (a turn that read
the internet still reads memory), and a write nobody named is nobody's to allow. An unreadable or invalid
file raises `PolicyError`, and the door refuses what it cannot judge.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import TYPE_CHECKING

from core import datadir
from core.plugins.domain.workload_spec import Namespace, ReadMode, WorkloadSpec, WorkloadType, WriteMode

if TYPE_CHECKING:
    from core.memory.door import Posture

__all__ = ["PolicyError", "Policy", "path", "current", "tainted", "derived", "namespace_of", "read_allowed",
           "write_mode"]


class PolicyError(ValueError):
    """The policy file is missing, unreadable, or not a `memory-namespace-policy`."""


def tainted(posture: Posture | None) -> bool:
    """Has the session read the internet? `None` or anything not exactly `False` is yes; reading memory is not taint."""
    return getattr(posture, "internet", None) is not False


def derived(posture: Posture | None) -> bool:
    """Does the sentinel say this write's words carry what it would have asked about? Only a literal `True` counts."""
    return getattr(posture, "derived", None) is True


@dataclass(frozen=True)
class Policy:
    rows: tuple[Namespace, ...]

    def row_of(self, canonical: str) -> Namespace | None:
        """The row whose `path` holds `canonical`, longest path winning, case-folded."""
        where = canonical.casefold()
        held = [r for r in self.rows if where == r.path.casefold()
                or (r.path.endswith("/") and where.startswith(r.path.casefold()))]
        return max(held, key=lambda r: len(r.path), default=None)

    def namespace_of(self, canonical: str) -> str:
        """The row's name, `""` when no row holds the note."""
        row = self.row_of(canonical)
        return row.name if row else ""

    def _row(self, namespace: str) -> Namespace | None:
        return next((r for r in self.rows if r.name == namespace), None)

    def read_allowed(self, namespace: str, posture: Posture | None) -> bool:
        row = self._row(namespace)
        if row is None or row.read is ReadMode.ALWAYS:
            return True
        return row.read is ReadMode.CLEAN and not tainted(posture)

    def write_mode(self, namespace: str) -> WriteMode:
        row = self._row(namespace)
        return row.write if row else WriteMode.NONE


def path() -> Path:
    return datadir.shipped_root() / "config" / "workloads" / "memory.json"


@lru_cache(maxsize=1)
def current() -> Policy:
    """The shipped policy, read once; a test that points `path` elsewhere clears this cache."""
    try:
        spec = WorkloadSpec.from_dict(json.loads(path().read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise PolicyError(f"memory policy unreadable ({type(exc).__name__})") from exc
    if spec.workload_type is not WorkloadType.MEMORY_NAMESPACE_POLICY or spec.namespaces is None:
        raise PolicyError("memory policy is not a memory-namespace-policy")
    return Policy(spec.namespaces)


def namespace_of(canonical: str) -> str:
    return current().namespace_of(canonical)


def read_allowed(namespace: str, posture: Posture | None) -> bool:
    return current().read_allowed(namespace, posture)


def write_mode(namespace: str) -> WriteMode:
    return current().write_mode(namespace)
