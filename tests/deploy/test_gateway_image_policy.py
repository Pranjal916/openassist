"""The shipped policy loads from exactly what the sentinel's `FROM scratch` image copies: a directory laid out from the Dockerfile's `COPY ... /app/config/...` lines, loaded by the real binary."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
DOCKERFILE = ROOT / "deploy" / "gateway.Dockerfile"


def _config_copies() -> list[tuple[str, str]]:
    copies = []
    for line in DOCKERFILE.read_text(encoding="utf-8").splitlines():
        parts = line.split()
        if len(parts) == 3 and parts[0] == "COPY" and parts[2].startswith("/app/config/") \
                and not parts[1].startswith("--"):
            copies.append((parts[1], parts[2]))
    return copies


def test_the_shipped_policy_loads_from_what_the_sentinel_image_copies(tmp_path, gateway_binary):
    copies = _config_copies()
    if not copies:
        raise AssertionError("gateway.Dockerfile copies nothing under /app/config")
    image = tmp_path / "image"
    for src, dst in copies:
        target = image / dst.removeprefix("/app/")
        target.parent.mkdir(parents=True, exist_ok=True)
        source = ROOT / src
        if source.is_dir():
            shutil.copytree(source, target)
        else:
            shutil.copy(source, target)
    done = subprocess.run(
        [str(gateway_binary), "-print-policy",
         "-policy", str(image / "config" / "policy.json")],
        capture_output=True, text=True, timeout=300,
        env={**__import__("os").environ, "OPENASSIST_POLICY_OVERLAY": str(tmp_path / "none.json")},
    )
    assert done.returncode == 0, (
        f"config/policy.json does not load from what the image copies: {done.stderr.strip()}")
