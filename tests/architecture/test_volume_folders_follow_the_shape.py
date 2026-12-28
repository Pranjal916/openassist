"""A folder made in console, agent or hostd code is made through `core/util/shape.py`, or a row says
why it need not be.
"""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCAN_ROOTS = ("core", "hostd")
_OS = {"mkdir", "makedirs"}
#: The two modules that are the shape, so a make there is the rule itself.
_THE_SHAPE = {"core/util/shape.py", "core/util/rootfd.py"}

_NO_VOLUME = "a host instance's own folder (`make serve`, no container and no volume), where no initializer has a row to apply"
_SCRATCH = "the call's own `mkdtemp` scratch folder under `/tmp`, which no volume reaches"
_TMPFS = "the runner's own `/workspace`, a tmpfs of a `read_only` container: no volume and no initializer"

#: `(file, function, call)` -> why this make need not take its folder's shape.
JUSTIFIED: dict[tuple[str, str, str], str] = {
    ("core/api/v1/notes.py", "_unpacked", "mkdir"): _SCRATCH,
    ("core/cli/childprocs.py", "build_gateway_binary", "mkdir"): _NO_VOLUME + ": the gateway binary's cache",
    ("core/cli/childprocs.py", "ensure_gateway_token", "mkdir"): _NO_VOLUME + ": the standing token a host instance keeps",
    ("core/cli/childprocs.py", "_write_gateway_config", "mkdir"): _NO_VOLUME + ": the gateway's config file",
    ("core/cli/memory_import.py", "unpack", "mkdir"): "the CLI's own `mkdtemp` scratch folder an archive is unpacked into",
    ("core/sandbox/runner/server.py", "handle_request", "mkdir"): _TMPFS,
    ("core/sandbox/runner/server.py", "handle_put", "mkdir"): _TMPFS + ": the `sources/` folder `fetch_source` writes into",
    ("core/sandbox/runner/protocol.py", "_fresh_dir", "mkdir"): _TMPFS + ": a run's own home, 0700",
    ("core/sandbox/runner/protocol.py", "run_home", "mkdir"): _TMPFS + ": the folder of the runs' homes, 0700",
    ("core/sandbox/host.py", "HostSandbox.put", "mkdir"): "the host driver's workspace, dev only and refused in a container",
    ("core/sandbox/host.py", "HostSandbox.run", "mkdir"): "the host driver's workspace, dev only and refused in a container",
    ("core/util/hops.py", "own_the_directory", "mkdir"): "a callee's own socket directory, 0750 by the hop table whatever its parent is, and refused unless the callee owns it",
}


def makes(source: str) -> set[tuple[str, str]]:
    """`(enclosing function, call)` for every folder make in `source`."""
    tree = ast.parse(source)
    names = _Names(tree)
    found: set[tuple[str, str]] = set()

    def visit(node: ast.AST, scope: tuple[str, ...]) -> None:
        for child in ast.iter_child_nodes(node):
            inner = scope + (child.name,) if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) else scope
            if isinstance(child, ast.Call) and (name := names.make_of(child)):
                found.add((".".join(scope), name))
            visit(child, inner)

    visit(tree, ())
    return found


class _Names:
    """What this file calls `os`, and the makes it imported by name, from its own imports."""

    def __init__(self, tree: ast.AST) -> None:
        self.os, self.bare = {"os"}, {}
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.os |= {a.asname or a.name for a in node.names if a.name == "os"}
            elif isinstance(node, ast.ImportFrom) and node.module == "os":
                self.bare |= {a.asname or a.name: a.name for a in node.names if a.name in _OS}

    def make_of(self, call: ast.Call) -> str | None:
        func = call.func
        if isinstance(func, ast.Name):
            return self.bare.get(func.id)
        if not isinstance(func, ast.Attribute):
            return None
        if isinstance(func.value, ast.Name) and func.value.id in self.os and func.attr in _OS:
            return func.attr
        # a `Path`'s, or anything else's: no class here has a `mkdir` that is not a folder make
        return "mkdir" if func.attr == "mkdir" and not (isinstance(func.value, ast.Name) and func.value.id in self.os) else None


def found_in_tree() -> dict[tuple[str, str, str], None]:
    seen: dict[tuple[str, str, str], None] = {}
    for base in SCAN_ROOTS:
        for path in sorted((ROOT / base).rglob("*.py")):
            relative = path.relative_to(ROOT).as_posix()
            if relative in _THE_SHAPE:
                continue
            for scope, name in sorted(makes(path.read_text(encoding="utf-8"))):
                seen[(relative, scope, name)] = None
    return seen


def test_every_folder_make_takes_its_folders_shape_or_names_the_reason_it_need_not():
    unexplained = sorted(set(found_in_tree()) - set(JUSTIFIED))
    assert not unexplained, (
        "a folder made with a bare `mkdir`: use `core.util.shape.ensure_folder` (or `rootfd.make` relative to a handle), or, if no volume is on the path, "
        f"add a row to JUSTIFIED saying why: {unexplained}")


def test_a_justified_row_names_a_make_that_is_still_there():
    stale = sorted(set(JUSTIFIED) - set(found_in_tree()))
    assert not stale, f"a row whose make is gone: remove it ({stale})"
    assert all(len(why) > 20 for why in JUSTIFIED.values())


def test_the_scan_sees_every_spelling_of_a_make():
    for source in ("p.mkdir()\n", "p.mkdir(parents=True, exist_ok=True)\n", "(a / b).parent.mkdir(parents=True)\n", "Path(p).mkdir(exist_ok=True)\n",
                   "import os\nos.mkdir(p)\n", "import os\nos.makedirs(p, exist_ok=True)\n", "import os as _os\n_os.makedirs(p)\n",
                   "from os import makedirs\nmakedirs(p)\n", "from os import mkdir as make\nmake(p, 0o700)\n", "import os\nos.mkdir(name, 0o700, dir_fd=fd)\n"):
        assert makes(source), source
    for source in ("import os\nos.path.exists(p)\n", "mkdir(p)\n", "makedirs(p)\n", "shape.ensure_folder(p)\n", "from os import rmdir\nrmdir(p)\n"):
        assert not makes(source), source


def test_the_scan_keys_a_make_by_the_function_it_sits_in():
    assert makes("class A:\n    def open(self):\n        self.p.mkdir()\n") == {("A.open", "mkdir")}
    assert makes("def outer():\n    def inner():\n        os.makedirs(p)\n") == {("outer.inner", "makedirs")}
