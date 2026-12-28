"""Every relative link in the root pages and under `docs/` reaches a file the tree has, and a `#section` on a
Markdown page reaches one of its headings."""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
LINK = re.compile(r"\]\(<?([^)\s>]+)>?(?:\s+\"[^\"]*\")?\)")
FENCE = re.compile(r"^(```|~~~).*?^\1", re.M | re.S)
CODE = re.compile(r"`[^`\n]*`")
HEADING = re.compile(r"^#{1,6}\s+(.+?)\s*#*\s*$", re.M)
ANCHOR = re.compile(r"""<a\s+(?:id|name)=["']([^"']+)["']""")
OUTSIDE = ("http://", "https://", "mailto:", "data:")


def links(text: str) -> list[str]:
    """The link targets of a page, code blocks and code spans left out."""
    return LINK.findall(CODE.sub("", FENCE.sub("", text)))


def slug(heading: str) -> str:
    """GitHub's anchor for a heading: lower case, links and markup dropped, spaces to hyphens."""
    heading = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", heading).strip().lower()
    return re.sub(r"[^\w\- ]", "", heading.replace("`", "")).replace(" ", "-")


def anchors(text: str) -> set[str]:
    found: set[str] = set(ANCHOR.findall(text))
    seen: dict[str, int] = {}
    for heading in HEADING.findall(FENCE.sub("", text)):
        base = slug(heading)
        count = seen.get(base, 0)
        found.add(base if count == 0 else f"{base}-{count}")
        seen[base] = count + 1
    return found


def _pages() -> list[str]:
    out = subprocess.run(["git", "ls-files", "-z", "*.md"], cwd=ROOT, capture_output=True, text=True, check=True).stdout
    return sorted(f for f in out.split("\0") if f.endswith(".md") and ("/" not in f or f.startswith("docs/"))
                  and (ROOT / f).is_file())


def broken(page: str) -> list[str]:
    source = ROOT / page
    text = source.read_text(encoding="utf-8")
    bad = []
    for target in links(text):
        if target.startswith(OUTSIDE) or "://" in target:
            continue
        path, _, section = target.partition("#")
        resolved = (source.parent / path).resolve() if path else source
        if not resolved.exists():
            bad.append(f"{page}: {target} (no such file)")
        elif section and resolved.suffix == ".md" and section not in anchors(resolved.read_text(encoding="utf-8")):
            bad.append(f"{page}: {target} (no such heading)")
    return bad


def test_every_relative_link_in_the_docs_resolves():
    bad = [line for page in _pages() for line in broken(page)]
    assert not bad, "fix the link or cut it:\n" + "\n".join(bad)


def test_the_check_reads_links_outside_code_and_slugs_headings_as_github_does():
    text = "see [a](x.md) and `[b](y.md)`\n\n```\n[c](z.md)\n```\n"
    assert links(text) == ["x.md"]
    assert slug("The vault (hostd)") == "the-vault-hostd"
    assert slug("Chat apps: the channels service") == "chat-apps-the-channels-service"
    assert anchors("# A\n## A\n<a id=\"x\"></a>") == {"a", "a-1", "x"}
    assert broken("docs/README.md") == []                                        # control: a page that links widely
