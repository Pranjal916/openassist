"""No process is handed a provider key in its environment (the vault holds them; hostd alone puts one on a call): static, over compose and the env files `mint-secrets.sh` writes, named by the catalog's `env_key` column."""

from __future__ import annotations

import json
import re
from pathlib import Path

import yaml

REPO = Path(__file__).resolve().parents[2]
COMPOSE = REPO / "docker-compose.yml"
MINT = REPO / "deploy" / "mint-secrets.sh"


def key_names() -> set[str]:
    rows = json.loads((REPO / "config" / "providers.json").read_text(encoding="utf-8"))["providers"]
    names = {row["env_key"] for row in rows if row.get("env_key")}
    assert {"ANTHROPIC_API_KEY", "OPENAI_API_KEY"} <= names, names
    return names


def environment_of(service: dict) -> dict[str, str]:
    env = service.get("environment") or {}
    if isinstance(env, list):
        return {item.partition("=")[0]: item.partition("=")[2] for item in env}
    return {str(k): "" if v is None else str(v) for k, v in env.items()}


def offences_in(compose: dict, minted: dict[str, list[str]]) -> list[str]:
    """Every place a provider key's name appears in a service's environment, its interpolated values, or an env file
    it names."""
    names = key_names()
    found = []
    for name, service in compose["services"].items():
        for key, value in environment_of(service).items():
            if key in names or any(n in value for n in names):
                found.append(f"{name}: environment {key}={value}")
        for ref in service.get("env_file") or []:
            filename = Path(str(ref)).name
            if filename not in minted:
                found.append(f"{name}: env_file {filename} is not one deploy/mint-secrets.sh writes")
            found += [f"{name}: {filename} holds {key}" for key in minted.get(filename, []) if key in names]
    return found


def minted_env_files() -> dict[str, list[str]]:
    """`{file: [variable, ...]}` from the `write_env "<file>" "VAR=value" ...` calls in the minting script."""
    text = MINT.read_text(encoding="utf-8")
    out = {}
    for match in re.finditer(r'^write_env "(?P<file>[\w.-]+\.env)"(?P<args>(?: \\\n[ \t]+"[^"\n]*")*)', text, re.M):
        out[match["file"]] = re.findall(r'"([A-Z][A-Z0-9_]*)=', match["args"])
    return out


def test_no_service_carries_a_provider_key_in_its_environment_or_its_env_files():
    compose = yaml.safe_load(COMPOSE.read_text(encoding="utf-8"))
    minted = minted_env_files()

    assert set(minted) == {"console.env", "agent.env", "vault.env", "sentinel.env"}, (
        f"the parse found {sorted(minted)}; a sweep that finds no file proves nothing")
    assert all(minted.values()), minted
    named = {Path(str(ref)).name for s in compose["services"].values() for ref in s.get("env_file") or []}
    assert named == set(minted), "a service names an env file the script does not write, or the reverse"
    assert offences_in(compose, minted) == []


def test_the_sweep_sees_a_key_wherever_one_is_put():
    """The control: the same sweep over a compose file and an env file that do carry one."""
    compose = {"services": {
        "core": {"environment": {"ANTHROPIC_API_KEY": "sk-x"}, "env_file": ["${HOME}/env/core.env"]},
        "hostd": {"environment": ["OPENAI_API_KEY=${OPENAI_API_KEY}"]},
        "other": {"environment": {"HARMLESS": "pass ${ANTHROPIC_API_KEY} along"}}}}

    found = offences_in(compose, {"core.env": ["OPENAI_API_KEY"]})

    assert len(found) == 4, found
    assert any("core: environment ANTHROPIC_API_KEY" in f for f in found)
    assert any("core: core.env holds OPENAI_API_KEY" in f for f in found)
    assert any("hostd: environment OPENAI_API_KEY" in f for f in found)
    assert any("other: environment HARMLESS" in f for f in found)
