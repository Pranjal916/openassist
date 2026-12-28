"""Every file of `contracts/` has one owner in the docs: a spec page links it from its **Contracts** line."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
COMPONENTS = ROOT / "docs" / "specs"
#: The specs, each with one **Contracts** line (the seam catalogue is not a component).
NOT_COMPONENTS = frozenset({"seams.md"})
LINK = re.compile(r"\]\((?:\.\./)+contracts/([^)#\s]+)\)")


def _contracts() -> list[str]:
    return sorted(p.name for p in (ROOT / "contracts").iterdir() if p.is_file())


def _pages() -> list[Path]:
    return sorted(p for p in COMPONENTS.glob("*.md") if p.name not in NOT_COMPONENTS)


def owners(texts: dict[str, str]) -> dict[str, list[str]]:
    """contract file -> the pages whose **Contracts** line links it."""
    found: dict[str, list[str]] = {}
    for page, text in texts.items():
        for line in text.splitlines():
            if line.startswith("**Contracts:**"):
                for name in LINK.findall(line):
                    found.setdefault(name, []).append(page)
    return found


def test_every_component_page_has_one_contracts_line():
    missing = [p.name for p in _pages() if sum(line.startswith("**Contracts:**") for line in p.read_text(encoding="utf-8").splitlines()) != 1]
    assert not missing, f"give each of these one **Contracts:** line (\"none of its own\" when it has none): {missing}"


def test_every_contract_is_linked_from_exactly_one_component_page():
    found = owners({p.name: p.read_text(encoding="utf-8") for p in _pages()})
    wrong = {name: found.get(name, []) for name in _contracts() if len(found.get(name, [])) != 1}
    assert not wrong, f"each contract needs exactly one owning page's **Contracts:** line: {wrong}"
    assert not set(found) - set(_contracts()), f"a **Contracts:** line links a file contracts/ does not have: {sorted(set(found) - set(_contracts()))}"


def test_the_check_refuses_an_unclaimed_and_a_twice_claimed_contract():
    line = "**Contracts:** [`a.json`](../../contracts/a.json)"
    assert owners({"x.md": line, "y.md": line}) == {"a.json": ["x.md", "y.md"]}
    assert owners({"x.md": "see [`a.json`](../../contracts/a.json)"}) == {}       # control: a link off the line is no claim
