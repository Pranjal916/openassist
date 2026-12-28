"""`deploy/journey.py` and its legs as one namespace, as the walls were written against.

A read finds the name in whichever module holds it; a write (monkeypatch's) lands on every module that holds it, so a
wall that calls `J.say` sees the patched `say`. Each `load()` re-runs every module, so a test starts with no failures counted and no image cached.
"""

from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path

DEPLOY = Path(__file__).resolve().parents[2] / "deploy"


class View:
    def __init__(self, modules: list) -> None:
        object.__setattr__(self, "_modules", modules)

    def __getattr__(self, name: str):
        for module in self._modules:
            if hasattr(module, name):
                return getattr(module, name)
        raise AttributeError(name)

    def __setattr__(self, name: str, value) -> None:
        for module in [m for m in self._modules if hasattr(m, name)] or self._modules[:1]:
            setattr(module, name, value)


def load() -> View:
    if str(DEPLOY) not in sys.path:
        sys.path.insert(0, str(DEPLOY))
    names = ["kit", "chat", *sorted(p.stem for p in (DEPLOY / "journey").glob("*.py") if p.stem not in ("__init__", "kit", "chat"))]
    fresh = [importlib.reload(importlib.import_module(f"journey.{name}")) for name in names]
    spec = importlib.util.spec_from_file_location("journey_runner", DEPLOY / "journey.py")
    runner = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(runner)
    return View([runner, *fresh])
