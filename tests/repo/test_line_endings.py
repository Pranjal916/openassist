"""Bash and the compose files are read by Linux containers and Git Bash, and a CR in either breaks every line."""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _tracked() -> list[str]:
    out = subprocess.run(
        ["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True, text=True
    ).stdout
    return sorted(p for p in out.split("\0") if p)


def _read_by_linux(path: str) -> bool:
    name = Path(path).name
    return name.endswith(".sh") or ("compose" in name and name.endswith((".yml", ".yaml")))


def _checked() -> list[str]:
    return [p for p in _tracked() if _read_by_linux(p) and (ROOT / p).is_file()]


def _has_cr(data: bytes) -> bool:
    return b"\r" in data


def test_there_are_files_to_check():
    names = _checked()
    assert any(p.endswith(".sh") for p in names), "no tracked shell script found"
    assert any(p.endswith("docker-compose.yml") for p in names), "no compose file found"


def test_no_tracked_script_or_compose_file_contains_a_carriage_return():
    offenders = [p for p in _checked() if _has_cr((ROOT / p).read_bytes())]
    assert offenders == [], f"CR bytes in files read by Linux: {offenders}"


def test_gitattributes_pins_those_files_to_lf():
    paths = _checked()
    out = subprocess.run(
        ["git", "check-attr", "-z", "eol", "--", *paths],
        cwd=ROOT,
        check=True,
        capture_output=True,
        text=True,
    ).stdout.split("\0")
    triples = zip(out[0::3], out[1::3], out[2::3], strict=False)
    unpinned = [path for path, _attr, value in triples if value != "lf"]
    assert unpinned == [], f".gitattributes does not set eol=lf for: {unpinned}"


def test_a_passing_twin_proves_the_detector_sees_a_crlf_file():
    assert _has_cr(b"set -e\r\necho hi\r\n")
    assert not _has_cr(b"set -e\necho hi\n")
