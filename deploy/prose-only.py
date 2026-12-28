"""Prove a staged commit changed nothing but prose.

Python is parsed on both sides with every docstring statement removed, and the two syntax trees
compared: identical trees mean no statement, expression or constant moved. Go is compared with
its comments stripped, its compiler directives kept, and whitespace collapsed outside literals.
A document passes by its path. Anything else is named and refused, because a reader has to look.

Run it on a staged diff: `uv run python deploy/prose-only.py`. `tests/deploy/test_prose_only.py` holds the classifier.
"""
from __future__ import annotations

import ast
import fnmatch
import pathlib
import re
import subprocess
import sys

#: Files whose whole content is prose for a reader. NARROWER THAN AN EXTENSION, because
#: `frontend/index.html` is the app's boot script, which a suffix test would call prose.
PROSE_GLOBS = ("*.md", "*/*.md", "*/*/*.md", "docs/*.html", "docs/*/*.html")

CODE_SUFFIXES = {".py", ".go"}

#: `//go:generate`, `//go:build` and friends are instructions to the compiler, not comments.
#: Stripping them would report a changed build constraint as prose.
GO_DIRECTIVE = re.compile(r"//(?:go|line|export|extern):")


def is_prose_path(path: str) -> bool:
    return any(fnmatch.fnmatchcase(path, glob) for glob in PROSE_GLOBS)


def strip_docstrings(tree: ast.AST) -> ast.AST:
    """Remove the docstring statement, rather than blanking its value.

    BLANKING WAS WRONG AND IT FAILED THE COMMON CASE: an absent docstring is an absent
    `ast.Expr`, so deleting one entirely reported CODE MOVED — which is the operation half of
    what this tool performs. Removing the node makes present, shortened and absent all compare
    equal. `tests/deploy/test_prose_only.py` drives the removal case.
    """
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            if (node.body and isinstance(node.body[0], ast.Expr)
                    and isinstance(node.body[0].value, ast.Constant)
                    and isinstance(node.body[0].value.value, str)):
                node.body = node.body[1:] or [ast.Pass()]
    return tree


def go_code(text: str) -> str:
    """Go with its comments gone, its directives kept, and whitespace collapsed outside literals.

    STRING-AWARE, because `"http://x"` is not a comment. Tracks the three literal forms Go has
    — quoted with escapes, backtick raw, rune — and collapses whitespace only in the spans
    between them, so reflowing a raw string is a code change and reindenting around it is not.
    """
    spans: list[tuple[str, str]] = []          # ("code" | "literal", text)
    buf: list[str] = []
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in "\"`'":
            spans.append(("code", "".join(buf)))
            buf = []
            quote, start = ch, i
            i += 1
            while i < n:
                if text[i] == "\\" and quote != "`":
                    i += 2
                    continue
                if text[i] == quote:
                    i += 1
                    break
                i += 1
            spans.append(("literal", text[start:i]))
            continue
        if GO_DIRECTIVE.match(text, i):
            end = text.find("\n", i)
            end = n if end == -1 else end
            spans.append(("code", "".join(buf)))
            buf = []
            spans.append(("literal", text[i:end]))   # kept verbatim, like a literal
            i = end
            continue
        if text.startswith("//", i):
            end = text.find("\n", i)
            i = n if end == -1 else end
            continue
        if text.startswith("/*", i):
            end = text.find("*/", i + 2)
            i = n if end == -1 else end + 2
            buf.append(" ")
            continue
        buf.append(ch)
        i += 1
    spans.append(("code", "".join(buf)))
    return " ".join(
        re.sub(r"\s+", " ", body).strip() if kind == "code" else body
        for kind, body in spans if body
    ).strip()


def staged() -> list[tuple[str, str]]:
    """Every staged path with its git status letter, from the index and not from disk."""
    out = subprocess.run(["git", "diff", "--cached", "--name-status", "-z"],
                         capture_output=True, text=True).stdout
    fields = [f for f in out.split("\0") if f]
    pairs: list[tuple[str, str]] = []
    i = 0
    while i < len(fields) - 1:
        status = fields[i][0]
        if status in "RC":                      # rename/copy carry two paths
            pairs.append((status, fields[i + 2]))
            i += 3
        else:
            pairs.append((status, fields[i + 1]))
            i += 2
    return pairs


def _show(ref: str, path: str) -> str | None:
    done = subprocess.run(["git", "show", f"{ref}:{path}"],
                          capture_output=True, text=True)
    return done.stdout if done.returncode == 0 else None


def verdict_for(status: str, path: str) -> tuple[bool, str]:
    """Is this one staged path a prose-only change, and the sentence saying why.

    BOTH SIDES COME FROM GIT — `HEAD:` and `:` — never from the working tree. Reading the after
    side off disk certified HEAD-against-worktree while claiming to certify the commit: staging
    a code edit and then restoring the file reported `prose only`, and staging a docstring hunk
    while a code edit sat unstaged reported `CODE MOVED`. Both are driven in the red-watch.
    """
    if is_prose_path(path):
        return True, {"A": "prose only  (a new document)",
                      "D": "prose only  (a document removed)"}.get(status, "prose only  (a document)")

    if pathlib.Path(path).suffix not in CODE_SUFFIXES:
        return False, "NOT CLASSIFIED — read it by eye"
    if status == "A":
        return False, "ADDED — new code is not a prose change"
    if status == "D":
        return False, "REMOVED — deleting code is not a prose change"

    before, after = _show("HEAD", path), _show("", path)
    if before is None or after is None:
        return False, "CANNOT READ BOTH SIDES — read it by eye"

    if pathlib.Path(path).suffix == ".py":
        try:
            same = (ast.dump(strip_docstrings(ast.parse(before)))
                    == ast.dump(strip_docstrings(ast.parse(after))))
        except SyntaxError as exc:
            return False, f"WILL NOT PARSE — {exc}"
    else:
        same = go_code(before) == go_code(after)
    return (True, "prose only") if same else (False, "CODE MOVED")


def main() -> int:
    changes = staged()
    if not changes:
        print("nothing staged")
        return 0

    worst = 0
    for status, path in changes:
        ok, why = verdict_for(status, path)
        print(f"  {why:44} {path}")
        worst = worst or (0 if ok else 1)
    print("PROSE ONLY" if worst == 0 else "SOMETHING ELSE CHANGED")
    return worst


if __name__ == "__main__":
    sys.exit(main())
