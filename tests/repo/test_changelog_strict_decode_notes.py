"""The Unreleased changelog names the two strict-decode refusals."""

from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def _unreleased() -> str:
    text = (ROOT / "CHANGELOG.md").read_text(encoding="utf-8")
    start = text.index("## [Unreleased]")
    end = text.find("\n## ", start + 1)
    return text[start:] if end == -1 else text[start:end]


def test_unreleased_changelog_names_the_cedar_key_refusal():
    assert "`cedar`" in _unreleased()


def test_unreleased_changelog_names_the_vault_tcp_refusal():
    assert "`services.vault.tcp`" in _unreleased()
