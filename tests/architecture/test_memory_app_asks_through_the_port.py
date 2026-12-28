"""`core.memory.app` reaches a model only through the `Asker` port."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP = ROOT / "core" / "memory" / "app"
PORTS = ROOT / "core" / "memory" / "ports.py"

#: Names that are a model call, in any module's spelling.
SEAMS = {"client_for", "metered_chat", "client_asker", "ClientAsker"}
#: Packages and modules whose import is a way to a model.
MODEL_MODULES = ("core.inference", "core.security.metered", "core.config.roles", "core.clients",
                 "core.memory.adapters.asker")
GAPS: set[str] = set()


def reaches_a_model(source: str) -> list[tuple[int, str]]:
    """`(line, what)` for each place a module imports a model path or names a model seam."""
    found = []
    for n in ast.walk(ast.parse(source)):
        if isinstance(n, ast.Import):
            found += [(n.lineno, a.name) for a in n.names if a.name.startswith(MODEL_MODULES)]
        elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            if n.module.startswith(MODEL_MODULES):
                found.append((n.lineno, n.module))
            # `from core.memory.adapters import asker` names the module through the package.
            found += [(n.lineno, f"{n.module}.{a.name}") for a in n.names
                      if f"{n.module}.{a.name}".startswith(MODEL_MODULES)
                      and not n.module.startswith(MODEL_MODULES)]
            found += [(n.lineno, a.name) for a in n.names if a.name in SEAMS]
        elif isinstance(n, ast.Attribute) and n.attr in SEAMS:
            found.append((n.lineno, n.attr))
        elif isinstance(n, ast.Name) and n.id in SEAMS:
            found.append((n.lineno, n.id))
        elif isinstance(n, ast.Call):
            # A string handed to a call (`getattr(mod, "ClientAsker")`); a bare string is prose.
            found += [(a.lineno, a.value) for a in n.args
                      if isinstance(a, ast.Constant) and isinstance(a.value, str) and a.value in SEAMS]
    return sorted(set(found))


def app_modules() -> list[Path]:
    return sorted(APP.rglob("*.py"))


def reaches_by_line() -> set[str]:
    """Every `importer -> imported` line the walk finds, as written in `GAPS`."""
    lines = set()
    for path in app_modules():
        rel = path.relative_to(ROOT).as_posix()
        lines |= {f"{rel} -> {what}"
                  for _line, what in reaches_a_model(path.read_text(encoding="utf-8"))}
    return lines


def test_nothing_in_app_reaches_a_model_except_the_named_gaps():
    unnamed = sorted(reaches_by_line() - GAPS)
    assert not unnamed, f"core.memory.app reaches a model other than through Asker: {unnamed}"


def test_every_named_gap_is_still_there():
    """The list only shrinks: a gap whose import went away is deleted from `GAPS`."""
    assert sorted(GAPS - reaches_by_line()) == []


def test_the_walk_reaches_curation_and_extraction():
    """Control: a path that moved would leave the walk empty and this wall green."""
    names = {p.name for p in app_modules()}
    assert {"curate.py", "extract.py", "retrieval.py"} <= names


def test_the_asker_port_is_declared_where_app_can_name_it():
    tree = ast.parse(PORTS.read_text(encoding="utf-8"))
    ports = {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}
    assert "Asker" in ports
    assert any(isinstance(n, ast.FunctionDef) and n.name == "ask" for n in ports["Asker"].body)


def test_the_walk_flags_every_spelling_and_ignores_prose():
    assert reaches_a_model("from core.inference.model import client_for\n") != []
    assert reaches_a_model("from core.security.metered import metered_chat as chat\n") != []
    assert reaches_a_model("x = model_mod.client_for('utility')\n") == [(1, "client_for")]
    assert reaches_a_model("import functools\nf = functools.partial(asker.ClientAsker, c)\n") == [
        (2, "ClientAsker")]
    assert reaches_a_model("c = getattr(asker_mod, 'ClientAsker')\n") == [(1, "ClientAsker")]
    assert reaches_a_model("from core.memory.adapters import asker\n") == [
        (1, "core.memory.adapters.asker")]
    assert reaches_a_model("from core.memory.ports import Asker\n") == []
    assert reaches_a_model('"""client_for ClientAsker"""\n# metered_chat\n') == []
