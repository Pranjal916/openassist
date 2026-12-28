"""`config/risk-profile.json`: the rows the risk profile scores a plugin by (`risk.Profile`), and the age a release may be and still
count as maintained. The floor is not in it: it is code (`risk.FLOOR`). It ships in the console's image and changes with a release. A
file that is missing, unreadable or not whole is `StoreError`, never a profile of no rows: a caller that scored with none would
call every plugin `high`, or fall back on a default nobody read."""

from __future__ import annotations

import json
from datetime import UTC, date, datetime
from pathlib import Path

from core import datadir
from core.plugins.domain.risk import Profile
from core.plugins.ports import StoreError

__all__ = ["load", "path", "today"]


def path() -> Path:
    return datadir.shipped_root() / "config" / "risk-profile.json"


def load(file: Path | None = None) -> Profile:
    try:
        return Profile.from_dict(json.loads((file or path()).read_text(encoding="utf-8")))
    except (OSError, ValueError) as exc:
        raise StoreError(f"the risk profile could not be read ({exc if isinstance(exc, ValueError) else type(exc).__name__})") from None


def today() -> date:
    """The day the profile is applied: UTC, so that the card and the tap of one day agree whatever the machine's zone."""
    return datetime.now(UTC).date()
