"""Prove a diff changes only comments, docstrings and docs.

    python tools/comment_only.py <base> <head>

Exit 0 only when every file changed between the refs is a modified `.md` or `.txt` file or
a modified `.py` file whose AST is unchanged once docstrings are stripped. Added, deleted
or renamed files (a rename is a delete plus an add) and every other file type, wherever
they live (including under `docs/`), are not comment-only.
Prints JSON `{comment_only, files: [{path, verdict, why}]}`; exit 1 when false, 2 on a
usage or git error (fails closed).
"""
from __future__ import annotations

import ast
import json
import subprocess
import sys
from pathlib import Path


class GitError(Exception):
    pass


def _git(*args: str, cwd: Path | None = None) -> str:
    done = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True)
    if done.returncode != 0:
        raise GitError(done.stderr.strip() or "git failed")
    return done.stdout


def _strip_docstrings(tree: ast.AST) -> ast.AST:
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)):
            body = node.body
            first = body[0] if body else None
            if (
                isinstance(first, ast.Expr)
                and isinstance(first.value, ast.Constant)
                and isinstance(first.value.value, str)
            ):
                node.body = body[1:] or [ast.Pass()]
    return tree


def _shape(source: str) -> str:
    return ast.dump(_strip_docstrings(ast.parse(source)))


def classify(base: str, head: str | None, status: str, path: str,
             root: Path | None = None) -> tuple[bool, str]:
    """Whether `path` changed only in comments or docstrings; `head` None reads the working tree."""
    is_py = path.endswith(".py")
    if not is_py and not path.endswith((".md", ".txt")):
        return False, "not a .py, .md or .txt file"
    if status != "M":
        kind = {"A": "added", "D": "deleted"}.get(status, "changed")
        return False, f"{'python' if is_py else 'docs'} file {kind}"
    if not is_py:
        return True, "docs path"
    try:
        old = _shape(_git("show", f"{base}:{path}", cwd=root))
        new = _shape(_git("show", f"{head}:{path}", cwd=root) if head
                     else (root or Path.cwd()).joinpath(path).read_text(encoding="utf-8"))
    except SyntaxError as exc:
        return False, f"syntax error: {exc.msg}"
    except (GitError, ValueError, OSError) as exc:
        return False, f"unreadable: {exc}"
    if old != new:
        return False, "code changed beyond comments and docstrings"
    return True, "only comments or docstrings changed"


def run(base: str, head: str) -> dict:
    out = _git("diff", "--name-status", "--no-renames", "-z", base, head)
    parts = [p for p in out.split("\0") if p]
    files = []
    for status, path in zip(parts[0::2], parts[1::2]):
        ok, why = classify(base, head, status[0], path)
        files.append({"path": path, "verdict": "comment-only" if ok else "code", "why": why})
    return {"comment_only": all(f["verdict"] == "comment-only" for f in files), "files": files}


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print("usage: comment_only.py <base> <head>", file=sys.stderr)
        return 2
    try:
        result = run(argv[0], argv[1])
    except GitError as exc:
        print(f"comment_only: {exc}", file=sys.stderr)
        return 2
    print(json.dumps(result, indent=2))
    return 0 if result["comment_only"] else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
