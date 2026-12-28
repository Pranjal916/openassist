"""The Docker SDK has one caller."""

from __future__ import annotations

import ast
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCAN_ROOTS = ("core", "hostd", "deploy", "tools")
ALLOWED = "core/rooms/adapters/engine.py"
#: What the engine is asked to make: value types only, no client, no error class, nothing that makes a call.
VALUE_TYPES_ONLY = "core/rooms/adapters/recipe.py"


def docker_imports(source: str) -> set[str]:
    found = set()
    for node in ast.walk(ast.parse(source)):
        names = ([a.name for a in node.names] if isinstance(node, ast.Import)
                 else [node.module or ""] if isinstance(node, ast.ImportFrom) and not node.level else [])
        found |= {name for name in names if name == "docker" or name.startswith("docker.")}
    return found


def imports_docker(source: str) -> bool:
    return bool(docker_imports(source))


def importers() -> set[str]:
    found = set()
    for base in SCAN_ROOTS:
        for path in sorted((ROOT / base).rglob("*.py")):
            if ".venv" not in path.parts and imports_docker(path.read_text(encoding="utf-8")):
                found.add(str(path.relative_to(ROOT)))
    return found


def test_only_the_broker_s_engine_module_calls_docker_and_the_recipe_imports_its_value_types():
    assert importers() == {ALLOWED, VALUE_TYPES_ONLY}
    assert docker_imports((ROOT / VALUE_TYPES_ONLY).read_text(encoding="utf-8")) == {"docker.types"}


def test_the_scan_sees_every_spelling_of_the_import():
    for source in ("import docker\n", "import docker.errors\n", "from docker import DockerClient\n",
                   "from docker.types import Mount\n", "def f():\n    import docker\n"):
        assert imports_docker(source), source
    for source in ("import dockerfile_parse\n", "from core.rooms import docker_thing\n", "import os\n"):
        assert not imports_docker(source), source


def test_importing_the_seam_or_the_cli_does_not_load_the_sdk():
    """The agent imports `core.sandbox` and every process imports `core.cli`."""
    code = "import sys, core.sandbox, core.cli, core.rooms.app.broker; sys.exit('docker' in sys.modules)"
    done = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
