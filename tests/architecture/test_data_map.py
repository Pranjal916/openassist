"""The data map (`docs/reference/data-map.md`) names every place the product keeps state, so a
new state home without a row fails here.
"""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
MAP = ROOT / "docs" / "reference" / "data-map.md"
COMPOSE = ROOT / "docker-compose.yml"


def _map() -> str:
    assert MAP.exists(), "docs/reference/data-map.md does not exist"
    return MAP.read_text(encoding="utf-8")


def _named_volumes() -> set[str]:
    import yaml

    doc = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    return set((doc.get("volumes") or {}).keys())


def _derived_defaults() -> set[str]:
    """Every default `datadir.derived(env, default)` resolves to in core/hostd — each is a file or directory of state under the data root."""
    found: set[str] = set()
    for base in (ROOT / "core", ROOT / "hostd"):
        for path in base.rglob("*.py"):
            for match in re.finditer(
                    r'derived\(\s*"[A-Z0-9_]+",\s*"([^"]+)"', path.read_text(encoding="utf-8")):
                if not (path == ROOT / "core" / "datadir.py" and match.group(1) == "x"):
                    found.add(match.group(1))
    return found


def _db_files() -> set[str]:
    """Every `*.db` basename the product code names in a string (tests name their own scratch databases, so test trees are not a source; an unquoted `core.db` is the Python package, not a file)."""
    found: set[str] = set()
    for base in (ROOT / "core", ROOT / "hostd", ROOT / "gateway"):
        for path in base.rglob("*"):
            if path.suffix not in (".py", ".go") or "_test" in path.name or "test_" in path.name:
                continue
            for match in re.finditer(r'["\']([A-Za-z0-9_-]+\.db)["\']',
                                     path.read_text(encoding="utf-8", errors="ignore")):
                found.add(match.group(1))
    return found


def _schema_dirs() -> set[str]:
    """Directories of numbered schema the code migrates from, named by the path the tree knows them by."""
    found: set[str] = set()
    schema = ROOT / "core" / "db" / "schema"
    if schema.is_dir() and any(schema.glob("[0-9]*.sql")):
        found.add("core/db/schema")
    return found


def _data_root_homes() -> set[str]:
    """The first name under a data root that core and hostd build a path from, `datadir.data_root() / "name"` (and `policy_dir()`, `fileindex_dir()`)."""
    found: set[str] = set()
    for base in (ROOT / "core", ROOT / "hostd"):
        for path in base.rglob("*.py"):
            if path == ROOT / "core" / "datadir.py":
                continue
            found.update(re.findall(r'(?:data_root|policy_dir|fileindex_dir)\(\)\s*/\s*"([^"]+)"',
                                    path.read_text(encoding="utf-8")))
    return found


def _gateway_ledger_files() -> set[str]:
    """The gateway's ledger basenames, from the literals that build their paths."""
    found: set[str] = set()
    internal = ROOT / "gateway" / "internal"
    packages = (internal / "policy", internal / "audit", internal / "execledger")
    for package in packages:
        for path in package.glob("*.go"):
            if path.name.endswith("_test.go"):
                continue
            if package.name == "policy" and not any(
                    word in path.name for word in ("ledger", "holds", "approvals")):
                continue
            text = path.read_text(encoding="utf-8")
            for match in re.finditer(r'filepath\.Join\([^)]*,\s*"([a-z0-9._-]+)"\s*\)', text):
                found.add(match.group(1))
            for match in re.finditer(r'"(gateway-%s\.jsonl)"', text):
                found.add(match.group(1).replace("%s", "YYYYMMDD"))
    return found


def _overlay_files() -> set[str]:
    """The filenames of the config overlays, from the table that names them."""
    from core.tools.overlay import OVERLAYS

    return set(OVERLAYS.values())


def _gateway_park_dir() -> set[str]:
    """The directory of parked calls under the audit directory, from the constant that names it."""
    text = (ROOT / "gateway" / "internal" / "policy" / "parks.go").read_text(encoding="utf-8")
    return set(re.findall(r'parksDirName\s*=\s*"([a-z0-9._-]+)"', text))


def test_every_compose_volume_is_on_the_map():
    text = _map()
    # A mention in prose does not document a volume; only a table row does.
    rows = set()
    for line in text.splitlines():
        match = re.match(r"\|\s*`([^`]+)`\s*\|", line)
        if match:
            rows.add(match.group(1))
    missing = sorted(name for name in _named_volumes() if name not in rows)
    assert not missing, f"compose volumes with no row on the data map: {missing}"


def test_every_derived_state_path_is_on_the_map():
    text = _map()
    missing = sorted(name for name in _derived_defaults() if name not in text)
    assert not missing, f"datadir.derived defaults with no row on the data map: {missing}"


def test_every_database_the_code_opens_is_on_the_map():
    text = _map()
    missing = sorted(name for name in _db_files() if name not in text)
    assert not missing, f"*.db files with no row on the data map: {missing}"


def test_every_schema_directory_is_on_the_map():
    text = _map()
    missing = sorted(name for name in _schema_dirs() if name not in text)
    assert not missing, f"schema directories with no row on the data map: {missing}"


def test_every_home_named_under_a_data_root_is_on_the_map():
    quoted = " ".join(re.findall(r"`([^`]+)`", _map()))
    found = _data_root_homes()
    assert {"gateway_token", "gateway.json", "api_token", "routing.json"} <= found, "the scan reads nothing"
    missing = sorted(name for name in found if name not in quoted)
    assert not missing, f"homes under the data root with no row on the data map: {missing}"


def test_every_gateway_ledger_file_is_on_the_map():
    text = _map()
    missing = sorted(name for name in _gateway_ledger_files() if name not in text)
    assert not missing, f"gateway ledger files with no row on the data map: {missing}"


def test_every_config_overlay_file_is_on_the_map():
    text = _map()
    missing = sorted(name for name in _overlay_files() if name not in text)
    assert not missing, f"config overlay files with no row on the data map: {missing}"


def test_the_gateways_parked_calls_directory_is_on_the_map():
    found = _gateway_park_dir()
    assert found == {"parked"}, "the scan reads the constant parks.go names the directory by"
    missing = sorted(name for name in found if f"`{name}/<id>.json`" not in _map())
    assert not missing, f"gateway directories with no row on the data map: {missing}"


def test_the_scan_of_derived_defaults_reads_the_data_directorys_own_file_index_default():
    assert "fileindex" in _derived_defaults()

