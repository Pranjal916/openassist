"""The reorganisation's numbers only fall: `package_surface.json` holds each one at today's count.

- `deep_imports.<pkg>`: `from core.<pkg>.<module> import ...` (or `import core.<pkg>.<module>`) in a
  `core/` file outside `<pkg>`; a caller should go through the package's facade.
- `protocols.<pkg>`: the Protocol classes of `<pkg>` with fewer than two implementations in `core/` and
  `hostd/`. A class implements one by naming it as a base, or by defining every public member it names.
- `route_sql`: `.execute(` calls under `core/api`; routes hold no SQL.
- `packages`: folders under `core/` holding Python (target 18).

A value above the baseline fails; so does a baseline above the value, so a drop is written down in the
commit that made it.
"""

from __future__ import annotations

import ast
import json
from collections import Counter, defaultdict
from pathlib import Path

from tests.architecture.strict_packages import HERE, ROOT

BASELINE = HERE / "package_surface.json"
TREES = ("core", "hostd")


def _sources() -> dict[Path, ast.Module]:
    found = {}
    for top in TREES:
        for path in sorted((ROOT / top).rglob("*.py")):
            found[path.relative_to(ROOT)] = ast.parse(path.read_text(encoding="utf-8"))
    return found


def _package(path: Path) -> str:
    """`memory` for core/memory/...; `hostd` for anything under hostd/."""
    return "hostd" if path.parts[0] == "hostd" else Path(path.parts[1]).stem


def _deep_imports(trees: dict[Path, ast.Module]) -> Counter[str]:
    found: Counter[str] = Counter()
    for path, tree in trees.items():
        if path.parts[0] != "core":
            continue
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                names = [node.module]
            elif isinstance(node, ast.Import):
                names = [alias.name for alias in node.names]
            else:
                continue
            for name in names:
                parts = name.split(".")
                if parts[0] == "core" and len(parts) >= 3 and parts[1] != _package(path):
                    found[f"deep_imports.{parts[1]}"] += 1
    return found


def _is_protocol(node: ast.ClassDef) -> bool:
    bases = [b.value if isinstance(b, ast.Subscript) else b for b in node.bases]
    return any(getattr(b, "id", getattr(b, "attr", None)) == "Protocol" for b in bases)


def _base_names(node: ast.ClassDef) -> set[str]:
    bases = [b.value if isinstance(b, ast.Subscript) else b for b in node.bases]
    return {getattr(b, "id", getattr(b, "attr", "")) for b in bases}


def _members(node: ast.ClassDef) -> set[str]:
    """Methods, class attributes and `self.x =` attributes the class body defines."""
    found: set[str] = set()
    for item in node.body:
        if isinstance(item, ast.FunctionDef | ast.AsyncFunctionDef):
            found.add(item.name)
            for sub in ast.walk(item):
                if isinstance(sub, ast.Attribute) and isinstance(sub.ctx, ast.Store) \
                        and getattr(sub.value, "id", "") == "self":
                    found.add(sub.attr)
        elif isinstance(item, ast.AnnAssign) and isinstance(item.target, ast.Name):
            found.add(item.target.id)
        elif isinstance(item, ast.Assign):
            found.update(t.id for t in item.targets if isinstance(t, ast.Name))
    return found


def _required(node: ast.ClassDef) -> set[str]:
    return {m for m in _members(node) if not m.startswith("_") or m == "__call__"}


def _thin_protocols(trees: dict[Path, ast.Module]) -> dict[str, list[str]]:
    classes = [(path, n) for path, tree in trees.items() for n in ast.walk(tree)
               if isinstance(n, ast.ClassDef)]
    by_name: dict[str, list[ast.ClassDef]] = defaultdict(list)
    for _, node in classes:
        by_name[node.name].append(node)

    def everything(node: ast.ClassDef, seen: frozenset[str] = frozenset()) -> set[str]:
        own = _members(node)
        for base in _base_names(node) - seen:
            for parent in by_name.get(base, []):
                own |= everything(parent, seen | {node.name})
        return own

    concrete = [(n, _base_names(n), everything(n)) for _, n in classes if not _is_protocol(n)]
    thin: dict[str, list[str]] = defaultdict(list)
    for path, proto in classes:
        if not _is_protocol(proto):
            continue
        required = _required(proto)
        impls = sum(1 for _, bases, members in concrete
                    if proto.name in bases or (required and required <= members))
        if impls < 2:
            thin[f"protocols.{_package(path)}"].append(proto.name)
    return {key: sorted(names) for key, names in thin.items()}


def _route_sql(trees: dict[Path, ast.Module]) -> int:
    return sum(1 for path, tree in trees.items() if path.parts[:2] == ("core", "api")
               for n in ast.walk(tree)
               if isinstance(n, ast.Call) and getattr(n.func, "attr", None) == "execute")


def _packages() -> int:
    return sum(1 for d in (ROOT / "core").iterdir()
               if d.is_dir() and not d.name.startswith((".", "_")) and any(d.rglob("*.py")))


def measure() -> dict[str, object]:
    """Every number the baseline holds, measured now."""
    trees = _sources()
    found: dict[str, object] = dict(_deep_imports(trees))
    found.update(_thin_protocols(trees))
    found["route_sql"] = _route_sql(trees)
    found["packages"] = _packages()
    return found


def render(values: dict[str, object]) -> str:
    """One key per line, sorted, so lanes edit different lines."""
    lines = [f"  {json.dumps(k)}: {json.dumps(values[k])}" for k in sorted(values)]
    return "{\n" + ",\n".join(lines) + "\n}\n"


def _size(value: object) -> int:
    return len(value) if isinstance(value, list) else int(value)  # type: ignore[call-overload]


def test_the_surface_numbers_only_fall():
    baseline = json.loads(BASELINE.read_text(encoding="utf-8"))
    now = measure()
    rose, fell = [], []
    for key in sorted(set(baseline) | set(now)):
        was, real = baseline.get(key, 0), now.get(key, 0)
        if isinstance(was, list) or isinstance(real, list):
            was, real = sorted(was or []), sorted(real or [])  # type: ignore[arg-type]
            new = sorted((Counter(real) - Counter(was)).elements())
            gone = sorted((Counter(was) - Counter(real)).elements())
            rose += [f"{key}: new {new}"] if new else []
            fell += [f"{key}: gone {gone}"] if gone else []
        elif _size(real) > _size(was):
            rose.append(f"{key}: {was} -> {real}")
        elif _size(real) < _size(was):
            fell.append(f"{key}: {was} -> {real}")
    assert not rose and not fell, (
        "package surface moved.\nRose (go through the facade, or give the Protocol a second "
        f"implementation): {rose}\nFell (write it down): {fell}\n"
        "Today's numbers, one line each for tests/architecture/package_surface.json:\n"
        + render({k: v for k, v in now.items() if _size(v)}))


def test_a_deep_import_and_a_thin_protocol_are_seen():
    trees = {
        Path("core/api/r.py"): ast.parse("from core.memory.store import S\nfrom core.memory import M\n"
                                         "import core.jobs.run\nfrom core.api.x import y\n"
                                         "def f(db):\n    db.execute('q')\n"),
        Path("core/memory/p.py"): ast.parse(
            "class Store(Protocol):\n    def get(self): ...\n"
            "class Two(Protocol):\n    def put(self): ...\n"
            "class A:\n    def put(self): ...\nclass B(Two): ...\n"),
    }
    assert _deep_imports(trees) == Counter({"deep_imports.memory": 1, "deep_imports.jobs": 1})
    assert _thin_protocols(trees) == {"protocols.memory": ["Store"]}
    assert _route_sql(trees) == 1


if __name__ == "__main__":
    print(render({k: v for k, v in measure().items() if _size(v) or "." not in k}), end="")
