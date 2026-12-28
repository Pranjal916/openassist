"""An approval card shows the real target of the action."""

from __future__ import annotations

import pytest

import core.security.approvals  # noqa: F401  first: `approvals` is every caller's import home (a cycle otherwise)
from core.security.approval_card import _rendered

PATHS = [
    "/Users/owner/Documents/deny-test.txt",
    "/mnt/Documents/Notes2024/Q3Report/summary.md",
    "/home/sam/Projects/Website2026/frontend/src/App.tsx",
    "~/Documents/Manuals/2025/Q4Forms/WarrantyQ4Copy.pdf",
    "/data/Photos/2024-07-14/IMG_4821.HEIC",
    "/Users/owner/Library/Mobile Documents/com~apple~CloudDocs/Budget2026v2.xlsx",
    "/srv/backups/dumps/db100/dump-full-100-2026_01_15-03_00_01.vma.zst",
    "/workspace/MyReportDraft2024/Chapter3/Figures/Fig3b_ResultsV2.png",
    "C:/Users/owner/OneDrive/Documents/Invoice2025Q4March.docx",
    "/mnt/notes/Daily/2026/11/2026-11-16.md",
    "/home/ana/code/website/core/security/approval_card.py",
    "/Volumes/External1/Music/Albums/Radiohead/OKComputer1997/01Airbag.flac",
    "/mnt/data/IoT/HomeAssistant2025/configuration.yaml",
    "/Users/owner/Desktop/Screenshot2026-11-16at9.41.03AM.png",
    "/projects/Client42/Proposals/ProposalV3Final/Proposal_v3_FINAL2.pdf",
    "./reports/AnnualReport2025Draft/AppendixB2Tables.csv",
    "/mnt/Documents/Checks1/deny-test.txt",
    "/var/lib/openassist/Spaces/Kitchen2026/Recipes/Lasagna4Ways.txt",
    "/Users/owner/Documents/Manuals/Scans2025Oct/Page_10142025.pdf",
    "/home/ana/Pictures/Travel/Trip2025/Harbour/DSC09123.JPG",
]


def test_twenty_paths():
    assert len(PATHS) == 20


@pytest.mark.parametrize("path", PATHS)
def test_the_card_keeps_the_path_of_a_write(path):
    assert path in _rendered({"path": path})
    shown = _rendered({"path": path, "content": "hello"})
    assert path in shown and "redacted" not in shown


def test_a_secret_in_the_content_is_still_hidden_beside_the_path():
    # Built at run time, so no secret-shaped literal sits in the tree for a scanner to find.
    secret = "sk" + "-" + "abcdefghijklmnop" + "qrstuvwxyz123456"
    shown = _rendered({"path": PATHS[0], "content": "api" + "_key=" + secret})
    assert PATHS[0] in shown
    assert secret not in shown
