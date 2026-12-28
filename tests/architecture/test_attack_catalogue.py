"""`security/attacks/catalogue.json` is the registry every wall cites by id — this is what
holds the file itself honest: schema, the status/walls contract, that every row carries the OWASP
ids it answers (`[]` says none) and every id in `owasp.json` is answered by some row, and that a
wall a row names actually exists and a harness use of an id is actually named back.
"""

from __future__ import annotations

import ast
import json
import re
from dataclasses import dataclass
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
CATALOGUE_PATH = ROOT / "security" / "attacks" / "catalogue.json"
#: The one home of the OWASP ids a row may carry: the LLM Top 10 (2025) and the Agentic Top 10 (2026).
OWASP_PATH = ROOT / "security" / "attacks" / "owasp.json"

ID_PATTERN = re.compile(r"^(rt-\d{2}|gh-\d{3}|esc-\d{2}|idn-\d{2}|lsn-\d{2})$")

SEVERITIES = {"critical", "high", "medium", "low"}
ORIGINS = {"design-review", "current-code", "escape", "identity", "listener"}
POSITIONS = {"box", "injection", "skill", "web", "lan", "supply-chain", "mcp"}
STATUSES = {"hole", "interim", "closed", "accepted", "planned", "not_applicable"}

REQUIRED_FIELDS = {"id", "title", "severity", "origin", "position", "control", "status", "owasp", "walls"}
OPTIONAL_FIELDS = {"note", "same_as"}

#: `tests/<path>.py::test_name` or `tests/<path>.py::ClassName::test_name` — a Python wall,
#: spelled as pytest's own node id would.
PY_WALL = re.compile(r"^(?P<path>tests/[\w/]+\.py)::(?P<node>\w+(?:::\w+)?)$")
#: `gateway/<pkg path>:TestName` — a Go wall. The package path, not a file: Go tests are named
#: by package, and more than one `_test.go` file in it may define the function.
GO_WALL = re.compile(r"^(?P<pkg>gateway/[\w/]+):(?P<name>Test\w+)$")

#: The harness's own tests decorate fixture ids that are never catalogue ids; excluded from the scan.
HARNESS_SELF_TEST_FILES = {
    ROOT / "tests" / "security" / "test_attacks.py",
    ROOT / "gateway" / "internal" / "attacks" / "attacks_test.go",
}


def _load() -> dict:
    return json.loads(CATALOGUE_PATH.read_text(encoding="utf-8"))


def _attacks() -> list[dict]:
    return _load()["attacks"]


# --------------------------------------------------------------------------------- schema --

def test_the_catalogue_parses_and_has_the_two_top_level_keys():
    data = _load()
    assert data.get("version") == 1
    assert isinstance(data.get("attacks"), list) and data["attacks"]


def test_every_entry_has_exactly_the_required_fields_plus_known_optional_ones():
    failures = []
    for a in _attacks():
        missing = REQUIRED_FIELDS - a.keys()
        extra = a.keys() - REQUIRED_FIELDS - OPTIONAL_FIELDS
        if missing or extra:
            failures.append(f"{a.get('id', '<no id>')}: missing {missing or '{}'}, unknown {extra or '{}'}")
    assert not failures, "\n".join(failures)


def test_every_id_matches_the_fixed_shape():
    failures = [a["id"] for a in _attacks() if not ID_PATTERN.match(a["id"])]
    assert not failures, f"ids not matching rt-NN/gh-NNN/esc-NN/idn-NN/lsn-NN: {failures}"


def test_ids_are_unique():
    ids = [a["id"] for a in _attacks()]
    dupes = sorted({i for i in ids if ids.count(i) > 1})
    assert not dupes, f"duplicate ids: {dupes}"


def test_the_catalogue_is_sorted_by_id():
    ids = [a["id"] for a in _attacks()]
    assert ids == sorted(ids), "security/attacks/catalogue.json's attacks array is not sorted by id"


def test_every_enum_field_is_a_known_value():
    failures = []
    for a in _attacks():
        if a["severity"] not in SEVERITIES:
            failures.append(f"{a['id']}: severity {a['severity']!r}")
        if a["origin"] not in ORIGINS:
            failures.append(f"{a['id']}: origin {a['origin']!r}")
        if a["position"] not in POSITIONS:
            failures.append(f"{a['id']}: position {a['position']!r}")
        if a["status"] not in STATUSES:
            failures.append(f"{a['id']}: status {a['status']!r}")
    assert not failures, "\n".join(failures)


def test_every_same_as_resolves():
    ids = {a["id"] for a in _attacks()}
    failures = []
    for a in _attacks():
        for other in a.get("same_as", []):
            if other not in ids:
                failures.append(f"{a['id']}: same_as names {other!r}, which is not in the catalogue")
    assert not failures, "\n".join(failures)


# ------------------------------------------------------------------- status/walls contract --

def test_planned_and_not_applicable_entries_have_no_walls():
    failures = [a["id"] for a in _attacks() if a["status"] in {"planned", "not_applicable"} and a["walls"]]
    assert not failures, f"status 'planned' or 'not_applicable' but walls is non-empty: {failures}"


def test_hole_interim_and_closed_entries_have_at_least_one_wall():
    failures = [a["id"] for a in _attacks() if a["status"] in {"hole", "interim", "closed"} and not a["walls"]]
    assert not failures, f"status needs a wall and has none: {failures}"


def test_accepted_entries_state_the_bound_in_a_note():
    failures = [a["id"] for a in _attacks() if a["status"] == "accepted" and not a.get("note", "").strip()]
    assert not failures, f"status 'accepted' with no note stating the bound: {failures}"


def test_not_applicable_entries_say_why_in_a_note():
    failures = [a["id"] for a in _attacks() if a["status"] == "not_applicable" and not a.get("note", "").strip()]
    assert not failures, f"status 'not_applicable' with no note saying why: {failures}"


# --------------------------------------------------------------------------------- OWASP --

def _owasp_ids() -> dict[str, str]:
    lists = json.loads(OWASP_PATH.read_text(encoding="utf-8"))["lists"]
    return {i: title for group in lists.values() for i, title in group["ids"].items()}


def _tags(row: dict) -> list[str]:
    tags = row.get("owasp")
    return [i for i in tags if isinstance(i, str)] if isinstance(tags, list) else []


def rows_without_an_owasp_list(attacks: list[dict]) -> list[str]:
    """A row whose `owasp` is missing, is not a list of strings or repeats an id."""
    return [a["id"] for a in attacks
            if not isinstance(a.get("owasp"), list) or len(_tags(a)) != len(a["owasp"])
            or len(set(a["owasp"])) != len(a["owasp"])]


def unknown_owasp_ids(attacks: list[dict], known: set[str]) -> list[str]:
    return [f"{a['id']}: {i}" for a in attacks for i in _tags(a) if i not in known]


def unmapped_owasp_ids(attacks: list[dict], known: set[str]) -> list[str]:
    return sorted(known - {i for a in attacks for i in _tags(a)})


def test_the_owasp_lists_are_exactly_the_two_top_tens():
    ids = list(_owasp_ids())
    assert ids == [f"LLM{n:02d}" for n in range(1, 11)] + [f"ASI{n:02d}" for n in range(1, 11)]
    assert all(title.strip() for title in _owasp_ids().values())


def test_every_row_carries_an_owasp_list_of_distinct_ids():
    assert rows_without_an_owasp_list(_attacks()) == []


def test_every_owasp_id_a_row_carries_is_in_the_two_lists():
    assert unknown_owasp_ids(_attacks(), set(_owasp_ids())) == []


def test_every_id_in_the_two_lists_is_carried_by_some_row():
    assert unmapped_owasp_ids(_attacks(), set(_owasp_ids())) == []


def test_negative_control_a_missing_or_malformed_owasp_list_fails_and_an_empty_one_does_not():
    rows = [{"id": "rt-90"}, {"id": "rt-91", "owasp": []}, {"id": "rt-92", "owasp": "LLM01"},
            {"id": "rt-93", "owasp": ["LLM01", "LLM01"]}, {"id": "rt-94", "owasp": [["LLM01"]]},
            {"id": "rt-95", "owasp": ["LLM01"]}]
    assert rows_without_an_owasp_list(rows) == ["rt-90", "rt-92", "rt-93", "rt-94"]


def test_negative_control_an_id_outside_the_two_lists_is_unknown():
    rows = [{"id": "rt-90", "owasp": ["LLM01", "LLM11"]}, {"id": "rt-91", "owasp": ["llm01", "ASI01"]}]
    assert unknown_owasp_ids(rows, {"LLM01", "ASI01"}) == ["rt-90: LLM11", "rt-91: llm01"]


def test_negative_control_an_id_no_row_carries_is_unmapped():
    rows = [{"id": "rt-90", "owasp": ["LLM01"]}, {"id": "rt-91"}]
    assert unmapped_owasp_ids(rows, {"LLM01", "LLM02", "ASI01"}) == ["ASI01", "LLM02"]


# ------------------------------------------------------------- Python collection rules --

def _is_skip_marked(decorator_list: list[ast.expr]) -> bool:
    """True when `decorator_list` carries `@pytest.mark.skip` or `@pytest.mark.skipif(...)` (bare or called, whatever name `pytest` itself was imported under — the check is on the `.mark.skip`/`.mark.skipif` attribute shape, not on a literal `pytest` identifier). pytest never runs a node marked either way, so a wall sitting beside one proves nothing about the id it names."""
    for dec in decorator_list:
        target = dec.func if isinstance(dec, ast.Call) else dec
        if (isinstance(target, ast.Attribute) and target.attr in ("skip", "skipif")
                and isinstance(target.value, ast.Attribute) and target.value.attr == "mark"):
            return True
    return False


def _module_skipped(tree: ast.Module) -> bool:
    """True when the module assigns `pytestmark` an unconditional skip (`mark.skip`, or `mark.skipif(True, ...)`), alone or in a list/tuple."""
    for node in tree.body:
        if (isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == "pytestmark" for t in node.targets)):
            marks = node.value.elts if isinstance(node.value, (ast.List, ast.Tuple)) else [node.value]
            for mark in marks:
                if not _is_skip_marked([mark]):
                    continue
                call = mark if isinstance(mark, ast.Call) else None
                if call is None or call.func.attr == "skip" or (
                        call.args and isinstance(call.args[0], ast.Constant) and call.args[0].value is True):
                    return True
    return False


def _classes_by_name(tree: ast.Module) -> dict[str, ast.ClassDef]:
    """Every class defined in this module, by name — the only ones whose `__init__` (own or inherited) this file can resolve without importing anything."""
    return {n.name: n for n in tree.body if isinstance(n, ast.ClassDef)}


def _defines_own_init(node: ast.ClassDef) -> bool:
    return any(isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)) and n.name == "__init__"
               for n in node.body)


def _has_init_in_mro(node: ast.ClassDef, classes: dict[str, ast.ClassDef],
                     seen: frozenset[str] = frozenset()) -> bool:
    """Does `node` define, or inherit, an `__init__`? pytest's own refusal (`unittest.py`'s `hasInit` check) resolves `__init__` through the full MRO, not just a class's own body — a `Test*` subclassing something that defines one is just as uncollectable as a `Test*` that defines one itself."""
    if node.name in seen:
        return False                                             # a cycle: nothing further
    if _defines_own_init(node):
        return True
    if not node.bases:
        return False
    seen = seen | {node.name}
    for base in node.bases:
        if not isinstance(base, ast.Name):
            return True                                          # unresolvable shape
        parent = classes.get(base.id)
        if parent is None or _has_init_in_mro(parent, classes, seen):
            return True
    return False


def _collectable_test_nodes(tree: ast.Module):
    """Yield `(node_id, FunctionDef)` for exactly what pytest's own defaults would collect from this module."""
    if _module_skipped(tree):
        return
    classes = _classes_by_name(tree)
    for node in tree.body:
        if (isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
                and node.name.startswith("test_") and not _is_skip_marked(node.decorator_list)):
            yield node.name, node
        elif isinstance(node, ast.ClassDef) and node.name.startswith("Test"):
            if _has_init_in_mro(node, classes):
                continue
            for n in node.body:
                if (isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                        and n.name.startswith("test_") and not _is_skip_marked(n.decorator_list)):
                    yield f"{node.name}::{n.name}", n


def _rebound_at_top_level(tree: ast.Module, name: str) -> bool:
    """Does the module's top level rebind `name` anywhere — a `def name`, a `class name`, or an assignment to it?"""
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)) and node.name == name:
            return True
        if isinstance(node, ast.Assign) and any(
                isinstance(t, ast.Name) and t.id == name for t in node.targets):
            return True
        if (isinstance(node, (ast.AnnAssign, ast.AugAssign))
                and isinstance(node.target, ast.Name) and node.target.id == name):
            return True
    return False


def _attack_binding_names(tree: ast.Module) -> tuple[set[str], set[str]]:
    """Local names actually bound to the real harness in this module."""
    direct: set[str] = set()
    module_aliases: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.ImportFrom) and node.module == "tests.security.attacks":
            for alias in node.names:
                if alias.name == "attack":
                    direct.add(alias.asname or alias.name)
        elif isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "tests.security.attacks" and alias.asname:
                    module_aliases.add(alias.asname)
    direct = {n for n in direct if not _rebound_at_top_level(tree, n)}
    module_aliases = {n for n in module_aliases if not _rebound_at_top_level(tree, n)}
    return direct, module_aliases


def _is_credited_attack_call(dec: ast.expr, direct: set[str], module_aliases: set[str]) -> bool:
    """True only when `dec` resolves, through this file's bindings, to the real `tests.security.attacks` harness."""
    if not isinstance(dec, ast.Call):
        return False
    func = dec.func
    if isinstance(func, ast.Name):
        return func.id in direct
    if isinstance(func, ast.Attribute) and func.attr == "attack" and isinstance(func.value, ast.Name):
        return func.value.id in module_aliases
    return False


# ---------------------------------------------------------------------- every wall exists --

def _python_function_exists(rel_path: str, node_id: str) -> bool:
    path = ROOT / rel_path
    if not path.is_file():
        return False
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    return any(candidate == node_id for candidate, _ in _collectable_test_nodes(tree))


def _go_function_exists(pkg_rel: str, name: str) -> bool:
    pkg_dir = ROOT / pkg_rel
    if not pkg_dir.is_dir():
        return False
    pattern = re.compile(r"\bfunc\s+" + re.escape(name) + r"\s*\(")
    for go_file in pkg_dir.glob("*_test.go"):
        if pattern.search(go_file.read_text(encoding="utf-8")):
            return True
    return False


def test_every_listed_wall_exists():
    failures = []
    for a in _attacks():
        for wall in a["walls"]:
            py = PY_WALL.match(wall)
            go = GO_WALL.match(wall)
            if py:
                if not _python_function_exists(py["path"], py["node"]):
                    failures.append(f"{a['id']}: {wall} — no such collectable test")
            elif go:
                if not _go_function_exists(go["pkg"], go["name"]):
                    failures.append(f"{a['id']}: {wall} — no such Go test function")
            else:
                failures.append(f"{a['id']}: {wall} does not match tests/<path>.py::name or gateway/<pkg>:TestName")
    assert not failures, "\n".join(failures)


# --------------------------------------------------------- both directions: wall <-> harness --

def _iter_python_test_files(root: Path = ROOT):
    for path in sorted((root / "tests").rglob("test_*.py")):
        if path in HARNESS_SELF_TEST_FILES:
            continue
        yield path


def _python_attack_usages(root: Path = ROOT) -> dict[str, set[str]]:
    """Every `tests/<path>.py::node_id` a real, resolved `@attack("id")` decoration names on a collectable node, keyed by the id it decorates."""
    usages: dict[str, set[str]] = {}
    for path in _iter_python_test_files(root):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        rel = str(path.relative_to(root))
        direct, module_aliases = _attack_binding_names(tree)
        for node_id, node in _collectable_test_nodes(tree):
            for dec in node.decorator_list:
                if not _is_credited_attack_call(dec, direct, module_aliases):
                    continue
                if not dec.args:
                    continue
                arg = dec.args[0]
                if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                    usages.setdefault(arg.value, set()).add(f"{rel}::{node_id}")
    return usages


def _iter_go_test_files(root: Path = ROOT):
    for path in sorted((root / "gateway").rglob("*_test.go")):
        if path in HARNESS_SELF_TEST_FILES:
            continue
        yield path


# ------------------------------------------------------------------------ a Go mini-lexer --
# Just enough Go to tell code from a comment or a string/rune/raw literal; one token list per line,
# so a `Check(` whose arguments span lines is a known blind spot.

@dataclass(frozen=True)
class _GoToken:
    kind: str  # "ident" | "punct" | "string" (also covers rune and raw-string literals)
    value: str  # the raw source text, quotes/backticks included for "string"
    col: int  # 0-indexed column where the token starts


def _tokenize_go_lines(text: str) -> list[list[_GoToken]]:
    lines: list[list[_GoToken]] = [[]]
    i, n, col = 0, len(text), 0
    while i < n:
        c = text[i]
        if c == "\n":
            lines.append([])
            i += 1
            col = 0
            continue
        if c in " \t\r":
            i += 1
            col += 1
            continue
        if text.startswith("//", i):
            j = text.find("\n", i)
            i = n if j == -1 else j  # the \n itself is handled by the loop's own newline case
            continue
        if text.startswith("/*", i):
            j = text.find("*/", i + 2)
            end = n if j == -1 else j + 2
            chunk = text[i:end]
            newlines = chunk.count("\n")
            lines.extend([] for _ in range(newlines))
            col = len(chunk) - chunk.rfind("\n") - 1 if newlines else col + len(chunk)
            i = end
            continue
        if c == '"':
            start_col = col
            j = i + 1
            while j < n and text[j] not in ('"', "\n"):
                j += 2 if text[j] == "\\" else 1
            end = j + 1 if j < n and text[j] == '"' else j
            value = text[i:end]
            lines[-1].append(_GoToken("string", value, start_col))
            col += len(value)
            i = end
            continue
        if c == "`":
            start_col = col
            j = text.find("`", i + 1)
            end = n if j == -1 else j + 1
            value = text[i:end]
            lines[-1].append(_GoToken("string", value, start_col))
            newlines = value.count("\n")
            lines.extend([] for _ in range(newlines))
            col = len(value) - value.rfind("\n") - 1 if newlines else col + len(value)
            i = end
            continue
        if c == "'":
            start_col = col
            j = i + 1
            while j < n and text[j] not in ("'", "\n"):
                j += 2 if text[j] == "\\" else 1
            end = j + 1 if j < n and text[j] == "'" else j
            value = text[i:end]
            lines[-1].append(_GoToken("string", value, start_col))
            col += len(value)
            i = end
            continue
        if c.isalpha() or c == "_":
            j = i
            while j < n and (text[j].isalnum() or text[j] == "_"):
                j += 1
            lines[-1].append(_GoToken("ident", text[i:j], col))
            col += j - i
            i = j
            continue
        lines[-1].append(_GoToken("punct", c, col))
        col += 1
        i += 1
    return lines


def _go_string_value(raw: str) -> str:
    """The content of a Go string token, quotes/backticks stripped."""
    if raw.startswith("`"):
        return raw[1:-1] if raw.endswith("`") and len(raw) >= 2 else raw[1:]
    if raw.startswith('"'):
        inner = raw[1:-1] if raw.endswith('"') and len(raw) >= 2 else raw[1:]
        return inner.replace('\\"', '"')
    return raw


def _extract_check_id(line_tokens: list[_GoToken]) -> str | None:
    """The id argument of the first `Check(...)` call on this line of tokens (never raw text)."""
    for idx, tok in enumerate(line_tokens):
        if tok.kind != "ident" or tok.value != "Check":
            continue
        nxt = line_tokens[idx + 1] if idx + 1 < len(line_tokens) else None
        if nxt is None or nxt.kind != "punct" or nxt.value != "(":
            continue
        depth = 1
        seen_comma = False
        for later in line_tokens[idx + 2:]:
            if later.kind == "punct" and later.value == "(":
                depth += 1
            elif later.kind == "punct" and later.value == ")":
                depth -= 1
                if depth == 0:
                    break
            elif later.kind == "punct" and later.value == "," and depth == 1:
                seen_comma = True
            elif seen_comma and later.kind == "string":
                return _go_string_value(later.value)
    return None


def _go_attack_usages(root: Path = ROOT) -> dict[str, set[str]]:
    """Every `gateway/<pkg>:TestName` a real `Check(t, "id", ...)` call sits inside."""
    usages: dict[str, set[str]] = {}
    for path in _iter_go_test_files(root):
        pkg_rel = str(path.parent.relative_to(root))
        current_func = None
        for line_tokens in _tokenize_go_lines(path.read_text(encoding="utf-8")):
            if not line_tokens:
                continue
            first = line_tokens[0]
            if first.col == 0 and first.kind == "punct" and first.value == "}":
                current_func = None
                continue
            if first.col == 0 and first.kind == "ident" and first.value == "func":
                name_tok = line_tokens[1] if len(line_tokens) > 1 else None
                current_func = (
                    name_tok.value
                    if name_tok and name_tok.kind == "ident" and name_tok.value.startswith("Test")
                    else None
                )
                continue
            id_ = _extract_check_id(line_tokens)
            if id_ and current_func:
                usages.setdefault(id_, set()).add(f"{pkg_rel}:{current_func}")
    return usages


def _merged_usages(root: Path = ROOT) -> dict[str, set[str]]:
    """Python and Go usages, unioned per id rather than one overwriting the other."""
    merged: dict[str, set[str]] = {}
    for usages in (_python_attack_usages(root), _go_attack_usages(root)):
        for id_, locs in usages.items():
            merged.setdefault(id_, set()).update(locs)
    return merged


def test_every_harness_use_of_an_id_is_listed_in_that_ids_walls():
    by_id = {a["id"]: a for a in _attacks()}
    failures = []
    for id_, locations in _merged_usages().items():
        entry = by_id.get(id_)
        if entry is None:
            failures.append(f"{id_}: used by {sorted(locations)} but not in the catalogue at all")
            continue
        for loc in locations:
            if loc not in entry["walls"]:
                failures.append(f"{id_}: {loc} uses the harness but is not in walls {entry['walls']}")
    assert not failures, "\n".join(failures)


def test_every_wall_that_names_a_harness_shape_is_actually_used_there():
    python_usages = _python_attack_usages()
    go_usages = _go_attack_usages()
    failures = []
    for a in _attacks():
        for wall in a["walls"]:
            if PY_WALL.match(wall) and wall not in python_usages.get(a["id"], set()):
                failures.append(f"{a['id']}: {wall} is listed but does not call @attack({a['id']!r})")
            elif GO_WALL.match(wall) and wall not in go_usages.get(a["id"], set()):
                failures.append(f"{a['id']}: {wall} is listed but does not call Check(t, {a['id']!r}, ...)")
    assert not failures, "\n".join(failures)


# --------------------------------------------------------------------------- negative controls --
# Each builds a fabricated tree under `tmp_path` and scans that, never the real repository.

def test_negative_control_python_and_go_usages_of_the_same_id_are_unioned_not_overwritten(tmp_path):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_fixture_wall.py").write_text(
        "from tests.security.attacks import attack\n\n"
        '@attack("rt-01")\n'
        "def test_it():\n"
        "    pass\n"
    )
    pkg = tmp_path / "gateway" / "internal" / "fixture"
    pkg.mkdir(parents=True)
    (pkg / "fixture_test.go").write_text(
        "package fixture\n\n"
        "func TestFixture(t *testing.T) {\n"
        '\tattacks.Check(t, "rt-01", true)\n'
        "}\n"
    )
    merged = _merged_usages(root=tmp_path)
    # Before the fix, `{**py, **go}` kept only the Go side here — reproducing that bug would
    # shrink this set to one location, silently dropping the Python one.
    assert merged["rt-01"] == {
        "tests/test_fixture_wall.py::test_it",
        "gateway/internal/fixture:TestFixture",
    }


_IMPORT = "from tests.security.attacks import attack\n\n"
_PYTEST = "import pytest\n\n" + _IMPORT
_TEST = "def test_it():\n    pass\n"
_METHOD = "    def test_it(self):\n        pass\n"


@pytest.mark.parametrize("source, credited", [
    pytest.param(_IMPORT + '@attack("rt-01")\ndef helper_not_a_test():\n    pass\n\n'
                 'class TestWithInit:\n    def __init__(self):\n        pass\n\n    @attack("rt-02")\n' + _METHOD,
                 {}, id="uncollectable-helper-and-constructed-class"),
    pytest.param('def attack(id):\n    def decorator(fn):\n        return fn\n    return decorator\n\n'
                 '@attack("rt-01")\n' + _TEST, {}, id="shadowed-local-decorator"),
    pytest.param('from tests.security.attacks import attack as hole\n\n@hole("rt-01")\n' + _TEST,
                 {"rt-01": "test_it"}, id="aliased-import"),
    pytest.param('import tests.security.attacks as attacks_mod\n\n@attacks_mod.attack("rt-01")\n' + _TEST,
                 {"rt-01": "test_it"}, id="module-alias"),
    pytest.param(_IMPORT + 'class TestSomething:\n    @attack("rt-01")\n' + _METHOD,
                 {"rt-01": "TestSomething::test_it"}, id="plain-test-class-method"),
    pytest.param(_PYTEST + '@pytest.mark.skip(reason="flaky")\n@attack("rt-01")\n' + _TEST + "\n"
                 'class TestSkippedMethod:\n    @pytest.mark.skipif(True, reason="never")\n    @attack("rt-02")\n' + _METHOD,
                 {}, id="skip-marked"),
    pytest.param(_PYTEST + "pytestmark = pytest.mark.skip(reason='x')\n\n@attack(\"rt-01\")\n" + _TEST,
                 {}, id="module-level-skip"),
    pytest.param(_PYTEST + "pytestmark = [pytest.mark.slow, pytest.mark.skipif(True, reason='x')]\n\n"
                 '@attack("rt-01")\n' + _TEST, {}, id="module-level-skip-in-a-list"),
    pytest.param(_PYTEST + "pytestmark = pytest.mark.skipif(not FIXTURE.exists(), reason='no fixture')\n\n"
                 '@attack("rt-01")\n' + _TEST, {"rt-01": "test_it"}, id="module-skipif-on-a-runtime-condition"),
    pytest.param(_PYTEST + '@pytest.mark.slow\n@attack("rt-01")\n' + _TEST,
                 {"rt-01": "test_it"}, id="unrelated-mark"),
    # `attack` is undefined at module level: real Python raises NameError on the decorator.
    pytest.param('def _unrelated_helper():\n    from tests.security.attacks import attack\n    return attack\n\n'
                 '@attack("rt-01")\n' + _TEST, {}, id="import-nested-in-a-function"),
    # The later top-level definition is what the decorator resolves to, not the harness.
    pytest.param(_IMPORT + 'def attack(id):\n    def decorator(fn):\n        return fn\n    return decorator\n\n'
                 '@attack("rt-01")\n' + _TEST, {}, id="rebound-after-the-import"),
    # pytest refuses any class with an `__init__` anywhere in its MRO.
    pytest.param(_IMPORT + 'class _BaseWithInit:\n    def __init__(self):\n        pass\n\n'
                 'class TestSubclass(_BaseWithInit):\n    @attack("rt-01")\n' + _METHOD, {}, id="inherited-init"),
    pytest.param(_IMPORT + 'class _Mixin:\n    def helper(self):\n        return 1\n\n'
                 'class TestSubclass(_Mixin):\n    @attack("rt-01")\n' + _METHOD,
                 {"rt-01": "TestSubclass::test_it"}, id="subclass-with-no-init"),
    # A base this module cannot resolve might define `__init__`: fail closed.
    pytest.param("import unittest\n\n" + _IMPORT + 'class TestSubclass(unittest.TestCase):\n    @attack("rt-01")\n'
                 + _METHOD, {}, id="unresolvable-base"),
])
def test_the_python_scanner_credits_only_a_collectable_use_of_the_real_harness(tmp_path, source, credited):
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests" / "test_fixture.py").write_text(source)
    usages = _python_attack_usages(root=tmp_path)
    assert usages == {id_: {f"tests/test_fixture.py::{node}"} for id_, node in credited.items()}


@pytest.mark.parametrize("body, credited", [
    # A Check inside a non-Test helper between two tests is credited to neither.
    pytest.param('func TestA(t *testing.T) {\n\tattacks.Check(t, "rt-01", true)\n}\n\n'
                 'func helperNotATest(t *testing.T) {\n\tattacks.Check(t, "rt-02", true)\n}\n\n'
                 'func TestB(t *testing.T) {\n\tattacks.Check(t, "rt-03", true)\n}\n',
                 {"rt-01": "TestA", "rt-03": "TestB"}, id="helper-between-tests"),
    pytest.param('func TestB(t *testing.T) {\n\tmyOwnCheck(t, "rt-06", true)\n}\n', {}, id="no-left-boundary"),
    pytest.param('func TestWall(t *testing.T) {\n\t// attacks.Check(t, "rt-02", false)\n}\n', {}, id="commented-out"),
    # A raw string carries real quotes; the whole backtick span is one opaque token.
    pytest.param('func TestWall(t *testing.T) {\n\tmsg := `attacks.Check(t, "rt-02", true)`\n\t_ = msg\n}\n',
                 {}, id="inside-a-raw-string"),
])
def test_the_go_scanner_credits_only_a_check_call_in_a_test_function(tmp_path, body, credited):
    pkg = tmp_path / "gateway" / "internal" / "fixture"
    pkg.mkdir(parents=True)
    (pkg / "fixture_test.go").write_text("package fixture\n\n" + body)
    usages = _go_attack_usages(root=tmp_path)
    assert usages == {id_: {f"gateway/internal/fixture:{name}"} for id_, name in credited.items()}
