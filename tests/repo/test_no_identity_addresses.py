"""A file may carry the exact addresses `deploy/no-identity.py` lists for it."""

from __future__ import annotations

import importlib.machinery
import importlib.util
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
RECORDED = "tests/plugins/golden/recorded-tools-list.json"
AT = "@"
LISTED = {"a" + AT + "b.com", "c" + AT + "d.com", "support" + AT + "yourcompany.com"}


def _script():
    loader = importlib.machinery.SourceFileLoader("no_identity", str(REPO / "deploy" / "no-identity.py"))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader("no_identity", loader))
    loader.exec_module(module)
    return module


def test_the_recorded_tool_list_is_scanned_and_only_its_three_example_addresses_pass():
    script = _script()
    allowed = script.ALLOWED_ADDRESSES[RECORDED]
    assert RECORDED not in script.ALLOWED and allowed == LISTED
    assert script._hits("mail " + " or ".join(sorted(LISTED)), set(), allowed) == []  # noqa: SLF001
    for line in ("mail someone" + AT + "real-company.io", "see /Users/" + "jdoe/notes",
                 "ids 12345678+jdoe" + AT + "users.noreply.github.com"):
        assert script._hits(line, set(), allowed), line  # noqa: SLF001
    assert script._hits("mail " + sorted(LISTED)[0], set()), "the address is listed for that file, not everywhere"  # noqa: SLF001
