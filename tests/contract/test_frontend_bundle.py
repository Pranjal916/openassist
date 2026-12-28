"""The built bundle and the Python shell that serves it."""
from __future__ import annotations

from pathlib import Path

import pytest

from tests import tree
from conftest import _tracked_files as tracked_files

ROOT = Path(__file__).resolve().parents[2]
DIST = ROOT / "core" / "ui" / "static" / "dist"

needs_bundle = pytest.mark.usefixtures("bundle")


# ------------------------------------------------- the bundle and its source ----

@needs_bundle
def test_the_built_bundle_matches_the_source_it_claims():
    """A bundle built earlier and left in place can be a week older than the `.tsx` beside it with nothing saying so."""
    from core.views.surfaces import ui as ui

    info = ui.build_info()
    assert info.get("built"), info.get("why")
    assert info.get("source_hash") == ui.source_hash(), "the bundle was built from other sources: run `npm run build` in frontend/"


def test_every_source_file_the_bundle_hash_digests_is_tracked_by_git():
    """This has already gone wrong once: source_hash() reads disk, so five view sources under frontend/src/views/data/ passed the bundle check for days while a bare `data/` .gitignore pattern kept them out of git entirely — a clean status over a tree a fresh clone could not rebuild."""
    # The shared listing (`tests/conftest.py`), filtered.
    root = Path(__file__).resolve().parents[2]
    tracked = {rel for rel in tracked_files() if rel.startswith("frontend")}
    on_disk = {str(p.relative_to(root))
               for p in (root / "frontend" / "src").rglob("*")
               if p.is_file() and p.suffix in (".ts", ".tsx", ".css", ".html")}
    missing = sorted(on_disk - tracked)
    assert not missing, (
        f"source files the bundle is built from are not in git: {missing} — "
        "check .gitignore for a pattern swallowing a source directory")


@needs_bundle
def test_the_shell_and_the_build_agree_on_the_filenames():
    """Two files name these independently: the Python shell writes the <script> and <link>, and `vite.config.ts` decides what the bundle is called."""
    from core.views.surfaces import ui as ui

    rendered = ui.page(env="dev")
    for asset in ("app.js", "app.css"):
        assert f"/app/static/dist/{asset}" in rendered, f"the shell never loads {asset}"
        assert (DIST / asset).exists(), f"the build produced no {asset}"


@needs_bundle
def test_the_entry_stylesheet_is_the_one_we_wrote():
    """For one build, the product's entire stylesheet was the graph library's theme."""
    css = (DIST / "app.css").read_text(encoding="utf-8")

    assert "tailwindcss" in css[:200], "app.css does not begin with the Tailwind banner, so it is not the sheet our build generates from src/."
    assert ".react-flow" not in css, "app.css contains the graph library's theme classes."


def test_node_is_a_development_dependency_and_nothing_more():
    """ADR-006's central promise. If an upgrade ever shells out to npm, a dependency resolver becomes a thing that can fail at 3am on a machine with nobody at it."""
    modules = ["core/api/door.py"]
    # `core/cli.py` is a package now, so it contributes one entry per module.
    modules += tree.relative_names("core/cli")
    for module in modules:
        source = (ROOT / module).read_text(encoding="utf-8")
        assert "npm " not in source and "npx " not in source, (
            f"{module} shells out to npm — production must never need Node at runtime")
