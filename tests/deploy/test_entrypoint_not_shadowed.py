"""A service's entrypoint program never sits where one of its volumes mounts (a launcher at /proxylist collided with the
proxylist volume and the stack did not start)."""

from __future__ import annotations

import shlex
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]


def test_no_entrypoint_lives_under_a_mount_of_its_own_service():
    services = yaml.safe_load((ROOT / "docker-compose.yml").read_text())["services"]
    for name, svc in services.items():
        entry = svc.get("entrypoint")
        program = entry[0] if isinstance(entry, list) and entry else shlex.split(entry)[0] if isinstance(entry, str) and entry.strip() else None
        if not program or not program.startswith("/"):
            continue
        for volume in svc.get("volumes") or []:
            target = _target(volume)
            if target:
                assert not (program == target or program.startswith(target.rstrip("/") + "/")), \
                    f"{name}: entrypoint {program} is under its mount {target}, so the volume hides the program"


def _target(volume) -> str | None:
    """A mount's container path: the long form's `target`, or the short form's last part (read from the right, a trailing option dropped)."""
    if isinstance(volume, dict):
        return volume.get("target")
    if not isinstance(volume, str) or ":" not in volume:
        return None
    parts = volume.split(":")
    if parts[-1] in {"ro", "rw", "z", "Z", "cached", "delegated", "consistent", "nocopy"} or "," in parts[-1]:
        parts = parts[:-1]
    return parts[-1] if parts[-1].startswith("/") else None


def test_the_target_reader_reads_the_spellings_compose_allows():
    assert _target("proxylist:/proxylist:ro") == "/proxylist"
    assert _target("${DIR:-./x}:/target") == "/target"
    assert _target({"type": "volume", "source": "s", "target": "/t"}) == "/t"
