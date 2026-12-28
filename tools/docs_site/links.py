"""MkDocs hook: send a relative link that leaves the site to where its target really lives.

WHY. The pages under `docs/` are written to be read in a checkout, so they link to what a checkout has:
`../STATUS.md`, `../README.md#what-it-costs-you`, source files (`../core/...`, `tests/...`), the maintainers' pages.
On the published site none of those resolves, and MkDocs rightly warns about each. Rewriting the pages would
edit accurate text to suit one renderer; this hook rewrites the link on its way into the build instead.

THE RULE, for every `[text](target)` outside code that names a file of the repository:
  * a page of the site: left as written (MkDocs checks it);
  * STATUS.md, SECURITY.md, CONTRIBUTING.md, CHANGELOG.md: the matching page under `project/`;
  * anything else that exists in the checkout (a source file, a folder, README.md, an excluded page):
    its address on GitHub, `blob/` for a file and `tree/` for a folder;
  * a target that exists nowhere is left alone, so MkDocs still reports it.

THE ROOT PAGES. `docs/project/*.md` are stubs holding one `--8<-- "STATUS.md"` line, which `pymdownx.snippets`
would include only AFTER this hook ran, with links relative to the repository root instead of the stub. So the hook
includes the file itself, rewriting its links from the root, and sets the page's edit link to that file.
"""

from __future__ import annotations

import posixpath
import re
from collections.abc import Callable
from pathlib import Path

REPO_URL = "https://github.com/selfhosted-agents/openassist"
BRANCH = "master"
DOCS = "docs"

#: The root files the site shows, and the page each one is shown on (relative to the docs folder).
PROJECT = {
    "STATUS.md": "project/status.md",
    "SECURITY.md": "project/security.md",
    "CONTRIBUTING.md": "project/contributing.md",
    "CHANGELOG.md": "project/changelog.md",
}

SNIPPET = re.compile(r'^--8<-- "([^"]+)"[ \t]*$', re.M)
#: Code is matched first so that a link written inside it is left as text: a fence, then a code span, then `](target`.
_TOKEN = re.compile(r"(?P<code>^(?P<fence>```|~~~).*?^(?P=fence)|`[^`\n]*`)|(?P<head>\]\(<?)(?P<target>[^)\s>]+)", re.M | re.S)
_OUTSIDE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9+.-]*:|/|#)")


def _rewrite_target(target: str, page_uri: str, base: str, root: Path, in_site: Callable[[str], bool]) -> str:
    """The new address of one link `target`, written in the page `page_uri` from the folder `base` (relative to the root)."""
    if _OUTSIDE.match(target):
        return target
    path, hash_, fragment = target.partition("#")
    repo_path = posixpath.normpath(posixpath.join(base, path))
    if repo_path == ".." or repo_path.startswith("../") or not (root / repo_path).exists():
        return target
    here = posixpath.dirname(page_uri) or "."
    if repo_path in PROJECT:
        return posixpath.relpath(PROJECT[repo_path], here) + hash_ + fragment
    if repo_path.startswith(DOCS + "/") and in_site(repo_path[len(DOCS) + 1 :]):
        return posixpath.relpath(repo_path[len(DOCS) + 1 :], here) + hash_ + fragment
    kind = "tree" if (root / repo_path).is_dir() else "blob"
    return f"{REPO_URL}/{kind}/{BRANCH}/{repo_path}{hash_}{fragment}"


def rewrite(markdown: str, page_uri: str, base: str, root: Path, in_site: Callable[[str], bool]) -> str:
    """`markdown` with every relative link that leaves the site pointed at its real address.

    `page_uri` is the page's path under the docs folder; `base` is the repository folder the links are
    written from (`docs/specs` for a page, `.` for a root file); `in_site` says whether a docs-relative path is a page of the site."""

    def one(match: re.Match[str]) -> str:
        if match["code"]:
            return match[0]
        return match["head"] + _rewrite_target(match["target"], page_uri, base, root, in_site)

    return _TOKEN.sub(one, markdown)


def on_page_markdown(markdown, page, config, files):
    """MkDocs hook: rewrite the page's own links, and include the root file a stub names."""
    root = Path(config.config_file_path).parent
    uri = page.file.src_uri

    def in_site(path: str) -> bool:
        found = files.get_file_from_path(path)
        return found is not None and not found.inclusion.is_excluded()

    def include(match: re.Match[str]) -> str:
        name = match[1]
        page.edit_url = f"{REPO_URL}/edit/{BRANCH}/{name}"
        return rewrite((root / name).read_text(encoding="utf-8"), uri, ".", root, in_site)

    markdown = rewrite(markdown, uri, posixpath.join(DOCS, posixpath.dirname(uri)), root, in_site)
    return SNIPPET.sub(include, markdown)
