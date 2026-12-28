"""The `core/cli` facade exports every handler the parser wires."""

from __future__ import annotations

import re
from pathlib import Path

import core.cli as cli

PKG = Path(cli.__file__).parent


def test_every_handler_the_parser_wires_is_exported_from_the_facade():
    wired = set(re.findall(r"func=(_cmd_\w+)", (PKG / "parser.py").read_text()))
    assert wired
    assert sorted(n for n in wired if not hasattr(cli, n)) == []
