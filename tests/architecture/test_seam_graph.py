"""`docs/reference/seam-graph.md` is generated from `docs/reference/seams.json` by `deploy/seam-
graph.py` — this holds the committed file against a fresh run of that script (a generated file
nobody regenerates is a hand-written file with a misleading header), and checks that every path
`seams.json` names is still real.
"""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SEAMS_JSON = ROOT / "docs" / "reference" / "seams.json"
SEAM_GRAPH_MD = ROOT / "docs" / "reference" / "seam-graph.md"


def _generator():
    """`deploy/seam-graph.py`, loaded by path: a hyphen in the filename makes it illegal to `import`."""
    path = ROOT / "deploy" / "seam-graph.py"
    spec = importlib.util.spec_from_file_location("openassist_seam_graph", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    return module


def test_the_seam_graph_is_what_the_generator_writes_today():
    generated = _generator().render()
    on_disk = SEAM_GRAPH_MD.read_text(encoding="utf-8")
    assert on_disk == generated, "docs/reference/seam-graph.md is stale: run `uv run python deploy/seam-graph.py`"


def test_every_seams_json_entry_has_the_required_fields():
    data = json.loads(SEAMS_JSON.read_text(encoding="utf-8"))
    required = {"name", "language", "declaration", "implementations", "composition_root"}
    failures = []
    for seam in data["seams"]:
        missing = required - seam.keys()
        if missing:
            failures.append(f"{seam.get('name', '<no name>')}: missing {missing}")
        if len(seam.get("implementations", [])) < 2:
            failures.append(
                f"{seam.get('name', '<no name>')}: fewer than two implementations — "
                "not a seam yet"
            )
    assert not failures, "\n".join(failures)


def test_every_path_in_seams_json_exists():
    data = json.loads(SEAMS_JSON.read_text(encoding="utf-8"))
    failures = []
    for seam in data["seams"]:
        paths = [seam["declaration"], seam["composition_root"], *seam["implementations"]]
        for rel in paths:
            if not (ROOT / rel).exists():
                failures.append(f"{seam['name']}: {rel} does not exist")
    assert not failures, "\n".join(failures)


def test_seam_names_are_unique():
    data = json.loads(SEAMS_JSON.read_text(encoding="utf-8"))
    names = [s["name"] for s in data["seams"]]
    dupes = sorted({n for n in names if names.count(n) > 1})
    assert not dupes, f"duplicate seam names: {dupes}"
