"""tools/docs_site/links.py: a relative link that leaves the docs site goes to the matching project page or to GitHub."""

from __future__ import annotations

import importlib.util
from pathlib import Path
from types import SimpleNamespace

SCRIPT = Path(__file__).resolve().parents[2] / "tools" / "docs_site" / "links.py"
spec = importlib.util.spec_from_file_location("docs_site_links", SCRIPT)
links = importlib.util.module_from_spec(spec)
spec.loader.exec_module(links)

BLOB = "https://github.com/selfhosted-agents/openassist/blob/master"
PAGES = {"how-it-works.md", "specs/seams.md", "project/status.md"}


def _tree(tmp_path: Path) -> Path:
    for name in ("STATUS.md", "README.md", "docs/how-it-works.md", "docs/specs/seams.md", "docs/maintainers/README.md",
                 "core/agent/loop.py", "tests/repo/ok.py"):
        (tmp_path / name).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / name).write_text("x\n", encoding="utf-8")
    return tmp_path


def _rewrite(text: str, root: Path, uri: str = "specs/seams.md", base: str = "docs/specs") -> str:
    return links.rewrite(text, uri, base, root, lambda path: path in PAGES)


def test_a_link_out_of_the_site_goes_where_its_target_lives(tmp_path):
    root = _tree(tmp_path)
    text = ("[a](../../STATUS.md#proof) [b](../../README.md#what-it-costs-you) [c](../../core/agent/loop.py) "
            "[d](../maintainers/README.md) [e](../../tests/repo) [f](../how-it-works.md#x) [g](https://example.org/a) "
            "[h](#here) [i](../../core/no_such.py)")
    assert _rewrite(text, root) == (
        f"[a](../project/status.md#proof) [b]({BLOB}/README.md#what-it-costs-you) [c]({BLOB}/core/agent/loop.py) "
        f"[d]({BLOB}/docs/maintainers/README.md) [e]({BLOB.replace('blob', 'tree')}/tests/repo) [f](../how-it-works.md#x) "
        "[g](https://example.org/a) [h](#here) [i](../../core/no_such.py)"
    ), "a site page, an address, an anchor and a target that exists nowhere are left as they are"


def test_a_link_in_code_is_left_as_text(tmp_path):
    root = _tree(tmp_path)
    text = "`[a](../../STATUS.md)`\n\n```md\n[b](../../STATUS.md)\n```\n"
    assert _rewrite(text, root) == text


def test_a_stub_includes_its_root_file_with_its_links_read_from_the_root(tmp_path):
    root = _tree(tmp_path)
    (root / "STATUS.md").write_text("# Status\n[how](docs/how-it-works.md) [src](core/agent/loop.py) [me](STATUS.md)\n", encoding="utf-8")
    (root / "mkdocs.yml").write_text("", encoding="utf-8")
    page = SimpleNamespace(file=SimpleNamespace(src_uri="project/status.md"), edit_url=None)
    in_site = SimpleNamespace(inclusion=SimpleNamespace(is_excluded=lambda: False))
    files = SimpleNamespace(get_file_from_path=lambda path: in_site if path in PAGES else None)
    config = SimpleNamespace(config_file_path=str(root / "mkdocs.yml"))
    out = links.on_page_markdown('---\ntitle: Status\n---\n\n--8<-- "STATUS.md"\n', page, config, files)
    assert f"[how](../how-it-works.md) [src]({BLOB}/core/agent/loop.py) [me](status.md)" in out
    assert page.edit_url.endswith("/edit/master/STATUS.md")
