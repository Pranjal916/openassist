"""No audited act defaults its `actor` to the owner: a default may only ever move a record out of
the owner's name (the sessions table and the approvals store hold the same rule).
"""

from __future__ import annotations

from pathlib import Path


def test_no_actor_default_in_core_says_owner():
    """A new `actor: str = "owner"` default is a red test rather than a review comment."""
    root = Path(__file__).resolve().parents[2]
    offenders: list[str] = []
    for source in sorted((root / "core").rglob("*.py")):
        text = source.read_text(encoding="utf-8", errors="replace")
        for line_no, line in enumerate(text.splitlines(), start=1):
            if 'actor: str = "owner"' in line or "actor: str = 'owner'" in line:
                offenders.append(f"{source.relative_to(root)}:{line_no}")
    assert offenders == [], f"an actor default names the owner again; the caller says who acts: {offenders}"
