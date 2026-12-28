"""No MCP server process ever runs in the agent container: the modules that speak to MCP servers
import no process API. A server runs in a room, reached through the rooms broker
(core/tools/mcp_session).
"""

from __future__ import annotations

import ast
from pathlib import Path

TOOLS = Path(__file__).resolve().parents[2] / "core" / "tools"
FORBIDDEN = {"subprocess", "multiprocessing", "pty", "asyncio.subprocess"}


def _imports(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text())):
        if isinstance(node, ast.Import):
            found |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            found.add(node.module)
            found |= {f"{node.module}.{a.name}" for a in node.names}
    return found


def test_the_mcp_modules_import_no_process_api():
    files = sorted(TOOLS.glob("mcp*.py"))
    assert {f.name for f in files} >= {"mcp.py", "mcp_session.py"}
    for path in files:
        assert not _imports(path) & FORBIDDEN, f"{path.name} imports a process API"
        text = path.read_text()
        assert "Popen" not in text and "os.system" not in text and "os.exec" not in text, path.name


def test_the_check_goes_red_on_a_process_import(tmp_path):
    bad = tmp_path / "mcp_bad.py"
    bad.write_text("import subprocess\n")
    assert _imports(bad) & FORBIDDEN
