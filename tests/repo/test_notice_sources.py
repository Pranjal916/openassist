"""A file copied from another project names its source in a header, and THIRD_PARTY_NOTICES.md lists that source."""

from __future__ import annotations

import re
from pathlib import Path

CANDIDATE = re.compile(r"^\W*source:", re.I)
ROOT = Path(__file__).resolve().parents[2]
NOTICE = ROOT / "THIRD_PARTY_NOTICES.md"
WALKED = ("core/skills/bundled",)
SUFFIXES = {".md", ".py"}
HEADER_LINES = 40
BLOCK = re.compile(r"^--- attributions in pasted sources ---\n(.*?)^--- end pasted sources ---",
                   re.S | re.M)
HEADER = re.compile(r"^\W*source:\s*(?P<name>[^@(;\n]+?)\s*(?:@\s*(?P<ref>[0-9a-f]{40}))?"
                    r"\s*(?:\([^)]*\))?\s*(?:;.*)?$", re.I)


def listed(notice_text: str) -> dict[str, str]:
    """THIRD_PARTY_NOTICES.md's pasted sources: name -> the rest of its line."""
    block = BLOCK.search(notice_text)
    assert block, "THIRD_PARTY_NOTICES.md has no `--- attributions in pasted sources ---` block"
    found = {}
    for line in block.group(1).splitlines():
        if line.strip():
            name, _, rest = line.partition(" -- ")
            found[name.strip()] = rest
    return found


def headers(root: Path, walked=WALKED) -> list[tuple[str, str | None, str | None]]:
    """(relative path, source name, commit or None) for every header in the walked files.

    Any `source:` line in the first lines is a header; one that does not parse (a short commit,
    a stray token) comes back with the name None so the walk fails on it instead of skipping it.
    """
    out = []
    for entry in walked:
        base = root / entry
        files = [base] if base.is_file() else sorted(base.rglob("*"))
        for path in files:
            if not path.is_file() or path.suffix not in SUFFIXES:
                continue
            for line in path.read_text(encoding="utf-8").splitlines()[:HEADER_LINES]:
                if not CANDIDATE.match(line):
                    continue
                found = HEADER.match(line)
                rel = path.relative_to(root).as_posix()
                out.append((rel, found["name"], found["ref"]) if found else (rel, None, line))
                break
    return out


def problems(root: Path, notice_text: str) -> list[str]:
    sources = listed(notice_text)
    said = []
    for rel, name, ref in headers(root):
        if name is None:
            said.append(f"{rel}: its header does not parse: {ref.strip()!r}")
        elif name not in sources:
            said.append(f"{rel}: its header names {name!r}, which THIRD_PARTY_NOTICES.md does not list")
        elif ref and ref not in sources[name]:
            said.append(f"{rel}: its header names commit {ref}, absent from the {name!r} line of THIRD_PARTY_NOTICES.md")
    return said


def test_every_header_in_the_tree_names_a_source_notice_lists():
    found = headers(ROOT)
    assert found, "the walk found no header at all; the walk or the header grammar is broken"
    assert problems(ROOT, NOTICE.read_text(encoding="utf-8")) == []


def test_the_pasted_recipes_all_carry_a_header():
    names = {rel for rel, _, _ in headers(ROOT)}
    recipes = {p.parent.name for p in (ROOT / "core/skills/bundled").glob("*/SKILL.md")
               if p.parent.name not in {"curate", "analyst"}}
    assert recipes, "no pasted recipe is shipped"
    for name in recipes:
        assert f"core/skills/bundled/{name}/SKILL.md" in names, f"{name} names no source"


def test_a_planted_header_that_names_an_unlisted_source_fails(tmp_path):
    (tmp_path / "core/skills/bundled/planted").mkdir(parents=True)
    (tmp_path / "core/skills/bundled/planted/SKILL.md").write_text(
        "---\nname: planted\ndescription: d\nsource: Acme Widgets @ " + "a" * 40
        + " (MIT)\n---\n\nbody\n", encoding="utf-8")
    (tmp_path / "core/skills/bundled/planted/engine.py").write_text(
        "# Source: Acme Widgets (MIT)\nx = 1\n", encoding="utf-8")
    notice = NOTICE.read_text(encoding="utf-8")
    said = problems(tmp_path, notice)
    assert len(said) == 2 and all("Acme Widgets" in line for line in said), said
    (tmp_path / "core/skills/bundled/planted/short.py").write_text(
        "# Source: Acme Widgets @ abc1234 (MIT)\nx = 1\n", encoding="utf-8")
    short = [line for line in problems(tmp_path, notice) if "short.py" in line]
    assert len(short) == 1 and "does not parse" in short[0], short
    (tmp_path / "core/skills/bundled/planted/short.py").unlink()
    # The control's own ground: the same planted files pass once the source is listed.
    listed_notice = notice.replace(
        "--- end pasted sources ---",
        "Acme Widgets -- Copyright (c) A -- MIT -- x -- " + "a" * 40 + "\n--- end pasted sources ---")
    assert problems(tmp_path, listed_notice) == []


def test_a_header_whose_commit_is_not_on_the_notice_line_fails(tmp_path):
    (tmp_path / "core/skills/bundled/moved").mkdir(parents=True)
    (tmp_path / "core/skills/bundled/moved/SKILL.md").write_text(
        "---\nname: moved\ndescription: d\nsource: Hermes Agent @ " + "b" * 40 + " (MIT)\n---\n\nx\n",
        encoding="utf-8")
    said = problems(tmp_path, NOTICE.read_text(encoding="utf-8"))
    assert len(said) == 1 and "commit" in said[0], said
