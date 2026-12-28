"""Every code path a doc cites exists."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ROOTS = ("core", "hostd", "gateway", "frontend/src", "deploy", "tools", "config", "tests")
PATH = re.compile(r"(?<![\w.@/-])(?:\.\./)*((?:" + "|".join(re.escape(r) for r in ROOTS) + r")/[A-Za-z0-9_./{}*<>…-]*)")
PATTERN_MARKS = ("{", "*", "<", "…")
SUFFIXES = (".py", ".ts", ".tsx", ".go")

#: (doc, cited path) -> why the mention of a path the tree no longer has is deliberate. Growing this list is a finding.
ALLOWED: dict[tuple[str, str], str] = {}


def _tracked() -> tuple[set[str], set[str]]:
    out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    files = {f for f in out.split("\0") if f}
    folders = {str(parent) for f in files for parent in Path(f).parents if str(parent) != "."}
    return files, folders


def cited(text: str) -> list[tuple[int, str]]:
    """The code paths a doc's text cites, by line, patterns left out."""
    found = []
    for number, line in enumerate(text.splitlines(), 1):
        for match in PATH.finditer(line):
            path = match.group(1)
            if any(mark in path for mark in PATTERN_MARKS):
                continue
            path = path.rstrip(".,:;)").split("::")[0].rstrip("/")
            found.append((number, path))
    return found


def exists(path: str, files: set[str], folders: set[str]) -> bool:
    module = path.rsplit(".", 1)[0] if "." in Path(path).name else path
    candidates = {path, module} | {stem + suffix for stem in (path, module) for suffix in SUFFIXES}
    return any(c in files or c in folders for c in candidates)


#: Frozen design history: kept as written, so a path it names may be gone.
FROZEN = "docs/archive/"


def _docs(files: set[str]) -> list[str]:
    return sorted(f for f in files if f.endswith(".md") and (f.startswith("docs/") or "/" not in f) and not f.startswith(FROZEN))


def test_every_code_path_a_doc_cites_exists():
    files, folders = _tracked()
    dead = []
    for doc in _docs(files):
        for number, path in cited((ROOT / doc).read_text(encoding="utf-8")):
            if (doc, path) not in ALLOWED and not exists(path, files, folders):
                dead.append(f"{doc}:{number}: {path}")
    assert not dead, "these docs cite paths the tree does not have; fix the path or cut the sentence:\n" + "\n".join(dead)


def test_every_allowed_mention_is_still_made_and_still_names_a_missing_path():
    files, folders = _tracked()
    for (doc, path), why in ALLOWED.items():
        assert why.strip(), (doc, path)
        assert path in {p for _, p in cited((ROOT / doc).read_text(encoding="utf-8"))}, f"{doc} no longer cites {path}: drop the row"
        assert not exists(path, files, folders), f"{path} exists again: drop the row"


def test_the_check_refuses_a_missing_path_and_skips_a_pattern():
    files, folders = _tracked()
    text = "see `core/no_such_module.py`, `core/memory/adapters/{fts,index}.py`, `tests/<area>/test_x.py` and `core/agent/specs.py`."
    paths = [p for _, p in cited(text)]
    assert paths == ["core/no_such_module.py", "core/agent/specs.py"]
    assert not exists("core/no_such_module.py", files, folders)
    assert exists("core/agent/specs.py", files, folders)                        # control: a real file passes
    assert exists("core/security/supersede.withdraw_superseded", files, folders)  # a module and its attribute
    assert exists("core/config/routing", files, folders)                        # a module without its suffix
    assert exists("tests/repo", files, folders)                                 # a folder
    assert [p for _, p in cited("../../core/agent/specs.py, xcore/a.py")] == ["core/agent/specs.py"]
