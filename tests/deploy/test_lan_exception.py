"""The LAN exception (`docs/specs/plugins.md`) is in one room's proxy and in no other process: compose hands the sentinel, edge, hostd and both shared proxies no input for it, the Go gateway reads no `lan` input, and only the rooms broker's per-room `egress.config` renders an allowed address."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
COMPOSE = yaml.safe_load((REPO / "docker-compose.yml").read_text(encoding="utf-8"))
#: A name or a value that is the exception's: `lan` as a word, or the smokescreen keys that would carry an address.
INPUT = re.compile(r"(^|[^a-z])lan([^a-z]|$)|allow[_-]?(addresses|address|ranges|range)|home[_-]?network", re.IGNORECASE)
HOLDERS = ("sentinel", "edge", "vault", "smokescreen", "smokescreen-edge")


def walk(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield str(key)
            yield from walk(item)
    elif isinstance(value, list):
        for item in value:
            yield from walk(item)
    else:
        yield str(value)


def test_the_sentinel_the_edge_hostd_and_the_shared_proxies_are_handed_no_lan_input():
    for name in HOLDERS:
        service = COMPOSE["services"][name]
        taken = [text for text in walk({k: v for k, v in service.items() if k not in ("healthcheck",)}) if INPUT.search(text)
                 and not re.fullmatch(r"--allow-address", text) and "OPENASSIST_MACHINE_HOST_IP" not in text]
        assert not taken, f"{name} is handed {taken}"


def test_the_shared_smokescreen_config_and_both_acls_name_no_address_or_range():
    for path in sorted((REPO / "config" / "smokescreen").glob("*.yaml")):
        body = yaml.safe_load(path.read_text(encoding="utf-8"))
        assert not [key for key in walk(body) if re.search(r"allow[_-]?(addresses|ranges)|unsafe", key)], path.name
        assert not [value for value in walk(body) if re.search(r"(^|\W)(10|192\.168|172\.(1[6-9]|2\d|3[01])|100\.(6[4-9]|[7-9]\d|1[01]\d|12[0-7]))\.\d+\.\d+", value)], path.name


def test_the_go_gateway_reads_the_names_of_a_specs_lan_entries_and_never_asks_the_public_allowlist_about_one():
    """The sentinel reads each lan entry's `host` in one place (`pluginfile.go`); no address or switch comes from the environment, and the allowlist loop reads `egress` alone."""
    found = []
    for path in (REPO / "gateway").rglob("*.go"):
        # `gateway/cmd/proxylist` is not the sentinel: it is the launcher in the vault's smokescreen image, and reads the model hosts.
        if path.name.endswith("_test.go") or path.parent.name == "proxylist":
            continue
        text = path.read_text(encoding="utf-8")
        found += [f"{path.relative_to(REPO)}: {m.group(0)}" for m in re.finditer(r'Getenv\("[A-Z_]*LAN[A-Z_]*"\)|json:"(?:address|port|scheme)"', text)]
    assert not found, found
    tagged = sorted(str(path.relative_to(REPO)) for path in (REPO / "gateway").rglob("*.go")
                    if not path.name.endswith("_test.go") and re.search(r'json:"lan[,"]', path.read_text(encoding="utf-8")))
    assert tagged == ["gateway/internal/policy/pluginfile.go"], tagged
    loader = (REPO / "gateway" / "internal" / "policy" / "pluginfile.go").read_text(encoding="utf-8")
    assert re.search(r"for _, host := range spec\.Egress \{\s*if !egress\.ValidName\(host\) \|\| !egress\.HostAllowed\(host, allowlist\)", loader)
    assert not re.search(r"HostAllowed\([^)]*(?:[Ll]an|entry)", loader), "a lan host is asked of egress_allowlist"


def test_only_the_rooms_broker_renders_an_allowed_address():
    holders = sorted(str(path.relative_to(REPO)) for path in (REPO / "core").rglob("*.py")
                     if re.search(r'"allow_addresses"', path.read_text(encoding="utf-8")))
    assert holders == ["core/workload/egress.py"], holders
