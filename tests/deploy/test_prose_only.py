"""The prose-only classifier, which decides whether a commit may claim it moved no code (loaded by path: `deploy/prose-only.py` has a hyphen)."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
TOOL = REPO / "deploy" / "prose-only.py"


def _tool():
    spec = importlib.util.spec_from_file_location("prose_only", TOOL)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


po = _tool()


@pytest.mark.parametrize(
    "source",
    [
        pytest.param('var u = "http://a//b"', id="a-url-in-a-string"),
        pytest.param("var r = `raw // not a comment`", id="a-raw-string"),
        pytest.param("c := '/'", id="a-slash-rune"),
        pytest.param('var s = "/* not a block */"', id="a-block-opener-in-a-string"),
        pytest.param("//go:build linux", id="a-build-directive"),
        pytest.param("//go:generate stringer -type=Kind", id="a-generate-directive"),
    ],
)
def test_what_is_not_a_comment_survives(source):
    """A `//` inside a literal is code, and a `//go:` line is an instruction to the compiler (stripping a build constraint would report it as prose)."""
    assert po.go_code(source) == source


@pytest.mark.parametrize(
    "before, after",
    [
        pytest.param('var u = "http://a/b"', 'var u = "http://c/d"', id="a-url-changes"),
        pytest.param("var r = `SELECT a\nFROM t`", "var r = `SELECT a FROM t`",
                     id="a-raw-string-is-reflowed"),
        pytest.param('var m = "hello  world"', 'var m = "hello world"',
                     id="whitespace-inside-a-string"),
        pytest.param("//go:build linux", "//go:build darwin", id="a-build-constraint-changes"),
        pytest.param("x := 2", "x := 3", id="a-number-changes"),
    ],
)
def test_a_change_inside_what_is_not_a_comment_is_code(before, after):
    """Negative controls: a stripper that split on `//` and collapsed whitespace called every one of these prose; the first three sit entirely inside a literal."""
    assert po.go_code(before) != po.go_code(after)


@pytest.mark.parametrize(
    "before, after",
    [
        pytest.param("// gone\nx := 1", "x := 1", id="a-line-comment-removed"),
        pytest.param("/* gone */\nx := 1", "x := 1", id="a-block-comment-removed"),
        pytest.param("// was this\nx := 1", "// is now that\nx := 1", id="a-comment-reworded"),
        pytest.param("x := 1 // trailing", "x := 1", id="a-trailing-comment-removed"),
        pytest.param("func f() {\n\treturn\n}", "func f() {\n    return\n}", id="reindented"),
    ],
)
def test_a_comment_change_is_prose(before, after):
    assert po.go_code(before) == po.go_code(after)


PY_BEFORE = '''"""A module docstring."""


def widen(n):
    """Doubles it."""
    return n * 2
'''


@pytest.mark.parametrize(
    "after, prose",
    [
        pytest.param(PY_BEFORE.replace("A module docstring.", "Shorter."), True, id="shortened"),
        pytest.param(PY_BEFORE.replace('"""A module docstring."""\n\n\n', ""), True,
                     id="module-docstring-deleted"),
        pytest.param(PY_BEFORE.replace('    """Doubles it."""\n', ""), True,
                     id="function-docstring-deleted"),
        pytest.param(PY_BEFORE.replace('    """Doubles it."""', "    # Doubles it."), True,
                     id="docstring-became-a-comment"),
        pytest.param(PY_BEFORE.replace("n * 2", "n * 3"), False, id="a-number-changed"),
        pytest.param(PY_BEFORE.replace('"""Doubles it."""', '"""Doubles it."""\n    del n'),
                     False, id="a-statement-added-under-the-docstring"),
    ],
)
def test_python_prose_is_separated_from_python_code(after, prose):
    """Deleting a docstring outright must read as prose, not as an absent `ast.Expr`."""
    import ast
    same = (ast.dump(po.strip_docstrings(ast.parse(PY_BEFORE)))
            == ast.dump(po.strip_docstrings(ast.parse(after))))
    assert same is prose


@pytest.mark.parametrize(
    "path, prose",
    [
        pytest.param("docs/manual/start-here.md", True, id="a-manual-page"),
        pytest.param("docs/design/p3-prototype.html", True, id="a-design-page"),
        pytest.param("frontend/index.html", False, id="the-apps-boot-html"),
        pytest.param("core/ui/static/dist/index.html", False, id="build-output"),
        pytest.param("core/api/door.py", False, id="python"),
    ],
)
def test_only_a_document_passes_on_its_path_alone(path, prose):
    """A `.html` suffix is not enough: the app's boot script and the built bundle are code."""
    assert po.is_prose_path(path) is prose
