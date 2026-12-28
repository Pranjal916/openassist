"""No Go source cites the deleted gateway/internal/envelopes package."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def test_no_go_source_cites_the_deleted_envelopes_package():
    offenders = []
    for path in sorted((ROOT / "gateway").rglob("*.go")):
        if "envelopes" in path.read_text(encoding="utf-8"):
            offenders.append(str(path.relative_to(ROOT)))
    assert offenders == [], f"stale envelopes citations: {offenders}"
