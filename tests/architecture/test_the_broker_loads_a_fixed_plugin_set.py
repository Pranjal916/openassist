"""The rooms broker is a trust boundary, and what it loads of `core.plugins` is a fixed list."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

#: Every first-party module `core/plugins/adapters/roomstore.py` imports, as it imports them today.
ROOMSTORE_IMPORTS = frozenset({
    "core.plugins.adapters.checked", "core.plugins.adapters.pending", "core.plugins.adapters.policystore",
    "core.plugins.domain.block", "core.plugins.domain.canonical", "core.plugins.domain.image", "core.plugins.domain.imagekey", "core.plugins.domain.toolspin",
    "core.plugins.ports", "core.rooms.domain.image", "core.rooms.domain.mounts", "core.rooms.ports", "core.workload.spec",
})
#: The only `core.plugins` module the broker's entrypoint imports.
SERVE_PLUGIN_IMPORTS = frozenset({"core.plugins.adapters.roomstore"})


def _imports(relative: str) -> set[str]:
    """The first-party modules a file imports, at any depth of its body; `from a import b` is `a.b` when `b` is a module."""
    found: set[str] = set()
    for node in ast.walk(ast.parse((ROOT / relative).read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module and not node.level:
            for alias in node.names:
                name = f"{node.module}.{alias.name}"
                is_module = (ROOT / name.replace(".", "/")).with_suffix(".py").is_file() or (ROOT / name.replace(".", "/")).is_dir()
                found.add(name if is_module else node.module)
    return {name for name in found if name.split(".")[0] in ("core", "hostd")}


def test_the_store_reader_imports_a_fixed_set():
    assert _imports("core/plugins/adapters/roomstore.py") == ROOMSTORE_IMPORTS


def test_the_broker_reaches_the_plugins_only_through_the_store_reader():
    plugins = {name for name in _imports("core/rooms/adapters/serve.py") if name.startswith("core.plugins")}
    assert plugins == SERVE_PLUGIN_IMPORTS
