"""`docs/reference/contracts/` is what `tools/gen_docs.py` makes of the contracts."""

from __future__ import annotations

import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _tool():
    spec = importlib.util.spec_from_file_location("gen_docs", ROOT / "tools" / "gen_docs.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_reference_is_what_the_contracts_make():
    tool = _tool()
    assert tool.stale(tool.pages()) == [], "stale: run `make docs-reference`"


def test_the_output_is_deterministic_and_covers_every_source():
    tool = _tool()
    made = tool.pages()
    assert made == tool.pages()
    assert {f"{name}.md" for name in tool.SCHEMAS} | {"api.md", "channels.md", "README.md"} == set(made)
    for path in ("/v1/models", "/v1/chat/completions", "/v1/embeddings", "/api/v1/health"):
        assert f"`{path}`" in made["api.md"], path
    assert "Authorization: Bearer" in made["api.md"] and "/api/v1/account" not in made["api.md"], "the stable four only, and how to call them"


def _enums(node, skip=("if", "then", "else", "not")):
    """Every enum value and const a schema names as a form a field takes."""
    if isinstance(node, dict):
        for key, value in node.items():
            if key in skip:
                continue
            if key == "enum":
                yield from value
            elif key == "const":
                yield value
            else:
                yield from _enums(value, skip)
    elif isinstance(node, list):
        for value in node:
            yield from _enums(value, skip)


def test_every_form_a_schema_names_is_on_its_page():
    """A cut description or a dropped branch once lost the `pypi` and `oci` forms of `image.ref`: each enum value must be on the page."""
    tool = _tool()
    made = tool.pages()
    for name in tool.SCHEMAS:
        schema = json.loads((ROOT / "contracts" / f"{name}.schema.json").read_text(encoding="utf-8"))
        missing = sorted(v for v in {json.dumps(v) for v in _enums(schema)} if f"`{v}`" not in made[f"{name}.md"])
        assert not missing, f"{name}.md does not show {missing}"


def test_a_required_key_behind_a_ref_is_bold_and_typed():
    page = _tool().pages()["permissions.md"]
    for field in ("image.kind", "image.ref", "secrets[].name", "lan[].host"):
        assert f"| **`{field}`** | " in page, field
    assert "| any |" not in page.split("## Shared types")[0].replace("`commands`", "")


def test_a_stale_page_or_a_stray_page_is_named(tmp_path, monkeypatch):
    tool = _tool()
    monkeypatch.setattr(tool, "OUT", tmp_path)
    made = {"a.md": "one\n"}
    (tmp_path / "a.md").write_text("two\n", encoding="utf-8")
    (tmp_path / "old.md").write_text("x\n", encoding="utf-8")
    assert tool.stale(made) == ["a.md", "old.md"]
    (tmp_path / "a.md").write_text("one\n", encoding="utf-8")
    (tmp_path / "old.md").unlink()
    assert tool.stale(made) == []                                         # control: a current folder passes


def test_each_row_marked_not_for_this_format_is_on_its_page_and_says_so():
    tool = _tool()
    made = tool.pages()
    for (page, field), said in tool.NOT_HERE.items():
        assert f"| `{field}` | " in made[f"{page}.md"] and said in made[f"{page}.md"], (page, field)
