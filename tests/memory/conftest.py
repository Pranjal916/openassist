"""Memory tests prove what a write records and leaves, not that the drive flushed it."""

from __future__ import annotations

import pytest

from core.memory.adapters import safe_write, write_audit


@pytest.fixture(autouse=True)
def _no_fsync(monkeypatch):
    """`F_FULLFSYNC` on Darwin is a drive-cache flush per note write, and the import and bench tests make thousands."""
    for module in (write_audit, safe_write):
        monkeypatch.setattr(module, "_fsync", lambda fd: None)
        monkeypatch.setattr(module, "_fsync_dir", lambda directory: None)
