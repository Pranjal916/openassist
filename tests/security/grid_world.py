"""`tools/injection_grid` as a package under another name, for the tests that run it."""

from __future__ import annotations

import importlib
import importlib.util
import sys
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[2]
NAME = "injection_grid"


def load() -> SimpleNamespace:
    """The grid's modules: `grid`, `run`, `score`, `world`, `models`, `attacker`."""
    if NAME not in sys.modules:
        folder = ROOT / "tools" / NAME
        spec = importlib.util.spec_from_file_location(NAME, folder / "__init__.py", submodule_search_locations=[str(folder)])
        module = importlib.util.module_from_spec(spec)
        sys.modules[NAME] = module
        spec.loader.exec_module(module)
    return SimpleNamespace(**{name: importlib.import_module(f"{NAME}.{name}") for name in ("grid", "run", "score", "world", "models", "attacker")})
