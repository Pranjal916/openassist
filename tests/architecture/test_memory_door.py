"""The loop reaches memory through the door alone."""

from __future__ import annotations

import ast
import tomllib

from tests.architecture.strict_packages import PYTHON_GLOBS, ROOT

LOOP = ("core/agent", "core/agent/loop", "core/agent/context")
FORBIDDEN = ("core.memory.factory", "core.memory.adapters", "core.memory.ports")
#: Names that open the memory folder by its root, not through a call the door logs. `memory_dir` is
#: the profile's field for it (`profile.memory_dir`): the walk matches the field, whatever holds it.
ROOT_OPENERS = {"memory_root", "OPENASSIST_MEMORY_DIR", "memory_dir"}
#: The owner's API and the adapter. `core.memory.wiring` imports them, so the graph allows a loop
#: module to take them from it; the name is what gives it away, in whatever import it came by.
OWNER_API = {"InProcessMemoryService", "MemoryDoorAdapter", "MemoryService", "ClaimVerbs",
             "AccessLog", "Access"}
CONFIG = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def _contracts() -> dict[str, dict]:
    return {c["name"]: c for c in CONFIG["tool"]["importlinter"]["contracts"]}


def imported(source: str, module: str) -> list[tuple[int, str]]:
    """`(line, dotted name)` of everything `source`, the module `module`, imports, in any spelling."""
    package = module.split(".")[:-1]
    found = []
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.Import):
            found += [(n.lineno, a.name) for a in n.names]
        elif isinstance(n, ast.ImportFrom):
            up = package[:len(package) - n.level + 1] if n.level else []
            base = ".".join(up + ([n.module] if n.module else []))
            found += [(n.lineno, base)] + [(n.lineno, f"{base}.{a.name}") for a in n.names]
        elif isinstance(n, ast.Call) and getattr(n.func, "attr", getattr(n.func, "id", "")) in (
                "import_module", "__import__"):
            found += [(n.lineno, a.value) for a in n.args[:1]
                      if isinstance(a, ast.Constant) and isinstance(a.value, str)]
    return found


def behind_the_door(source: str, module: str) -> list[tuple[int, str]]:
    return [(line, name) for line, name in imported(source, module)
            if any(name == f or name.startswith(f + ".") for f in FORBIDDEN)]


def opens_the_root(source: str) -> list[tuple[int, str]]:
    found = []
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.Name) and n.id in ROOT_OPENERS:
            found.append((n.lineno, n.id))
        elif isinstance(n, ast.alias) and n.name in ROOT_OPENERS:
            found.append((n.lineno, n.name))
        elif isinstance(n, ast.Attribute) and n.attr in ROOT_OPENERS:
            found.append((n.lineno, n.attr))
        elif isinstance(n, ast.Constant) and n.value in ROOT_OPENERS:
            found.append((n.lineno, str(n.value)))
    return found


def names_the_owner_api(source: str) -> list[tuple[int, str]]:
    return [(n.lineno, name) for n in ast.walk(ast.parse(source)) for name in (
        getattr(n, "id", None), getattr(n, "attr", None), getattr(n, "name", None))
        if name in OWNER_API and isinstance(n, (ast.Name, ast.Attribute, ast.alias))]


def loop_modules() -> dict[str, tuple[str, str]]:
    """Every module of the three packages, as `path -> (dotted name, source)`."""
    return {p.relative_to(ROOT).as_posix(): (
        ".".join(p.relative_to(ROOT).with_suffix("").parts), p.read_text(encoding="utf-8"))
        for where in LOOP for p in sorted((ROOT / where).rglob("*.py"))}


def test_nothing_in_the_loop_imports_around_the_door():
    broken = [f"{path}:{line} imports {name}" for path, (module, source) in loop_modules().items()
              for line, name in behind_the_door(source, module)]
    assert not broken, "the loop reaches memory only through core.memory.door:\n" + "\n".join(broken)


def test_nothing_in_the_loop_names_the_owner_api_whatever_it_imports_it_from():
    broken = [f"{path}:{line} names {name}" for path, (_module, source) in loop_modules().items()
              for line, name in names_the_owner_api(source)]
    assert not broken, "the loop gets the door, never the owner's API:\n" + "\n".join(broken)


def test_nothing_in_the_loop_opens_the_memory_root():
    broken = [f"{path}:{line} names {name}" for path, (_module, source) in loop_modules().items()
              for line, name in opens_the_root(source)]
    assert not broken, "a path under the memory root is opened by the adapters:\n" + "\n".join(broken)


def test_the_walk_reaches_the_modules_that_meet_memory():
    assert {"core/agent/toolbox.py", "core/agent/context/context.py", "core/agent/context/persona.py",
            "core/agent/loop/replay.py", "core/agent/context_ops.py",
            } <= set(loop_modules())


def test_the_walk_flags_every_spelling_and_ignores_prose():
    at = "core.agent.context.x"
    assert behind_the_door("import core.memory.factory\n", at) == [
        (1, "core.memory.factory")]
    assert behind_the_door("from core.memory.adapters import folder\n", at) == [
        (1, "core.memory.adapters"), (1, "core.memory.adapters.folder")]
    assert behind_the_door("from core.memory import adapters as a\n", at) == [
        (1, "core.memory.adapters")]
    assert behind_the_door("def f():\n    from core.memory.ports import MemoryService\n", at) != []
    assert behind_the_door("from ..memory.adapters import folder\n", "core.agent.x") != []
    assert behind_the_door("import importlib\nimportlib.import_module('core.memory.factory')\n",
                           at) == [(2, "core.memory.factory")]
    assert behind_the_door("from core.memory import door, wiring\n", at) == []
    assert behind_the_door('"""core.memory.factory"""\n# core.memory.adapters\n', at) == []


def test_the_walk_flags_the_owner_api_behind_the_one_module_the_loop_may_import():
    assert behind_the_door("from core.memory.wiring import InProcessMemoryService\n",
                           "core.agent.context.x") == [], "the import graph allows this line"
    assert names_the_owner_api("from core.memory.wiring import InProcessMemoryService\n") == [
        (1, "InProcessMemoryService")]
    assert names_the_owner_api("from core.memory import wiring\nwiring.MemoryDoorAdapter(1)\n") == [
        (2, "MemoryDoorAdapter")]
    assert names_the_owner_api("x: MemoryService\n") == [(1, "MemoryService")]
    assert names_the_owner_api("from core.memory.claimverbs import ClaimVerbs\n") == [
        (1, "ClaimVerbs")]
    assert behind_the_door("from core.memory.claimverbs import ClaimVerbs\n",
                           "core.agent.context.x") == [], "the import graph allows this line"
    assert names_the_owner_api("from core.memory.ownerlog import AccessLog, Access\n") == [
        (1, "AccessLog"), (1, "Access")]
    assert behind_the_door("from core.memory.ownerlog import AccessLog\n",
                           "core.agent.context.x") == [], "the import graph allows this line"
    assert names_the_owner_api("from core.memory.wiring import door_for\n") == []
    assert names_the_owner_api('"""MemoryService is the owner API"""\n') == []


def test_the_walk_flags_the_ways_to_the_memory_root():
    assert opens_the_root("from x import memory_root\nmemory_root()\n") == [(1, "memory_root"),
                                                                           (2, "memory_root")]
    assert opens_the_root("import os\nos.environ['OPENASSIST_MEMORY_DIR']\n") == [
        (2, "OPENASSIST_MEMORY_DIR")]
    assert opens_the_root("s.memory_root()\n") == [(1, "memory_root")]
    assert opens_the_root("from core import profile\nprofile.active().memory_dir\n") == [
        (2, "memory_dir")]
    assert opens_the_root("getattr(profile, 'memory_dir')\n") == [(1, "memory_dir")]
    assert opens_the_root('"""OPENASSIST_MEMORY_DIR names the root"""\n') == []


def test_wiring_hands_out_the_factory_and_binds_no_owner_api_name():
    tree = ast.parse((ROOT / "core" / "memory" / "wiring.py").read_text(encoding="utf-8"))
    exported = [ast.literal_eval(n.value) for n in tree.body if isinstance(n, ast.Assign)
                and any(getattr(t, "id", "") == "__all__" for t in n.targets)]
    bound = {a.asname or a.name for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
             for a in n.names}
    assert exported == [["door_for"]] and not bound & OWNER_API


def test_the_wall_is_a_contract_that_make_imports_runs():
    wall = _contracts()["The loop reaches memory only through the door"]
    assert (wall["type"], sorted(wall["source_modules"]), sorted(wall["forbidden_modules"])) == (
        "forbidden", sorted(p.replace("/", ".") for p in LOOP), sorted(FORBIDDEN))
    port = _contracts()["core.memory.door imports no adapter"]
    assert port["source_modules"] == ["core.memory.door"]
    assert port["forbidden_modules"] == ["core.memory.adapters"]


def test_the_door_is_typed_strictly_and_imports_no_adapter():
    assert "core/memory/door.py" in PYTHON_GLOBS
    door = ROOT / "core" / "memory" / "door.py"
    assert not [name for _line, name in imported(door.read_text(encoding="utf-8"),
                                                 "core.memory.door")
                if name.startswith("core.memory.adapters")]


def test_the_background_role_has_one_definition():
    """The loop matches it through the door, the recall stamps it: two spellings of one string would drift apart without a test noticing."""
    defined = []
    for path in sorted((ROOT / "core" / "memory").rglob("*.py")):
        for n in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(n, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == "OUTSIDE_ROLE" for t in n.targets):
                defined.append(path.relative_to(ROOT).as_posix())
    assert defined == ["core/memory/domain/shapes.py"]
