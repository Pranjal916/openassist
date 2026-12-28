"""tools/comment_only.py over a temp git repo."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "comment_only.py"

BASE_PY = '''"""Mod."""

def f(a, b=1):
    """Doc."""
    # note
    return "x" + str(a)

def g():
    return 2
'''


def _git(repo: Path, *args: str) -> str:
    return subprocess.run(
        ["git", "-C", str(repo), "-c", "user.email=t@t", "-c", "user.name=t", *args],
        check=True, capture_output=True, text=True,
    ).stdout.strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    _git(tmp_path, "init", "-q")
    (tmp_path / "a.py").write_text(BASE_PY)
    (tmp_path / "README.md").write_text("hi\n")
    (tmp_path / "app.ts").write_text("// a\nconst x = 1;\n")
    _git(tmp_path, "add", "-A")
    _git(tmp_path, "commit", "-qm", "base")
    return tmp_path


def _check(repo: Path, edits: dict[str, str | None]) -> tuple[int, dict]:
    for name, text in edits.items():
        if text is None:
            (repo / name).unlink()
        else:
            (repo / name).write_text(text)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "change")
    done = subprocess.run(
        [sys.executable, str(SCRIPT), "HEAD~1", "HEAD"],
        cwd=repo, capture_output=True, text=True,
    )
    return done.returncode, json.loads(done.stdout) if done.stdout else {}


def test_docstring_edit_ok(repo):
    code, out = _check(repo, {"a.py": BASE_PY.replace("Doc.", "New doc.").replace('"""Mod."""', '"""Other."""')})
    assert code == 0 and out["comment_only"] is True


def test_comment_only_edit_ok(repo):
    code, out = _check(repo, {"a.py": BASE_PY.replace("# note", "# different note")})
    assert code == 0 and out["files"][0]["verdict"] == "comment-only"


def test_string_literal_change_not_ok(repo):
    code, out = _check(repo, {"a.py": BASE_PY.replace('"x"', '"y"')})
    assert code == 1 and out["comment_only"] is False


def test_default_argument_change_not_ok(repo):
    code, _ = _check(repo, {"a.py": BASE_PY.replace("b=1", "b=2")})
    assert code == 1


def test_moved_function_not_ok(repo):
    swapped = BASE_PY.split("\n\ndef g")[0].split('"""Mod."""\n')[1]
    moved = '"""Mod."""\n\ndef g():\n    return 2\n' + swapped + "\n"
    code, _ = _check(repo, {"a.py": moved})
    assert code == 1


def test_new_file_not_ok(repo):
    code, out = _check(repo, {"b.py": "x = 1\n"})
    assert code == 1 and out["files"][0]["why"] == "python file added"


def test_markdown_edit_ok(repo):
    code, out = _check(repo, {"README.md": "changed\n"})
    assert code == 0 and out["comment_only"] is True


def test_docs_dir_python_edit_not_ok(repo):
    (repo / "docs").mkdir()
    (repo / "docs" / "tool.py").write_text("x = 1\n")
    (repo / "docs" / "seams.json").write_text("{}\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "docs")
    code, out = _check(repo, {"docs/tool.py": "x = 2\n"})
    assert code == 1 and out["files"][0]["verdict"] == "code"
    code, out = _check(repo, {"docs/seams.json": '{"a": 1}\n'})
    assert code == 1 and out["files"][0]["verdict"] == "code"


def test_docs_dir_markdown_edit_ok(repo):
    (repo / "docs").mkdir()
    (repo / "docs" / "a.md").write_text("a\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "docs")
    code, _ = _check(repo, {"docs/a.md": "b\n"})
    assert code == 0


def test_markdown_deleted_not_ok(repo):
    code, out = _check(repo, {"README.md": None})
    assert code == 1 and out["files"][0]["why"] == "docs file deleted"


def test_markdown_added_not_ok(repo):
    code, out = _check(repo, {"NEW.md": "new\n"})
    assert code == 1 and out["files"][0]["why"] == "docs file added"


def test_markdown_rename_not_ok(repo):
    _git(repo, "mv", "README.md", "MOVED.md")
    code, out = _check(repo, {})
    assert code == 1 and not out["comment_only"]


def test_ts_comment_edit_not_ok(repo):
    code, _ = _check(repo, {"app.ts": "// b\nconst x = 1;\n"})
    assert code == 1


@pytest.mark.parametrize("side", ["old", "new"])
def test_syntax_error_not_ok(repo, side):
    if side == "old":
        (repo / "a.py").write_text("def (:\n")
        _git(repo, "add", "-A")
        _git(repo, "commit", "-qm", "broken")
        code, out = _check(repo, {"a.py": BASE_PY})
    else:
        code, out = _check(repo, {"a.py": "def (:\n"})
    assert code == 1 and "syntax error" in out["files"][0]["why"]


def test_bad_ref_fails_closed(repo):
    done = subprocess.run([sys.executable, str(SCRIPT), "nope", "HEAD"], cwd=repo, capture_output=True, text=True)
    assert done.returncode == 2


def test_usage_error():
    assert subprocess.run([sys.executable, str(SCRIPT)], capture_output=True).returncode == 2
