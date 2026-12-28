"""Where a plugin is made and when it last shipped: the maintenance input of the risk profile (`docs/specs/plugins.md`).

Whoever lists a plugin reads this off the upstream repository, because the pinned image says nothing of it: `mcp/filesystem` stops at 1.0.2,
from 2025-09, while the repository it is built from goes on releasing. A plugin with nothing recorded counts as unmaintained.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, timedelta
from typing import Any

from core.plugins.domain.fields import exact, text

__all__ = ["Upstream", "maintained"]

_REPOSITORY = r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}/[A-Za-z0-9._-]{1,100}"
_DAY = r"[0-9]{4}-[0-9]{2}-[0-9]{2}"


@dataclass(frozen=True)
class Upstream:
    #: `owner/name` on GitHub.
    repository: str
    #: The newest release's day.
    last_release: date
    #: A repository its owner archived is not live.
    archived: bool = False

    @classmethod
    def from_dict(cls, raw: object) -> Upstream:
        body = exact(raw, ("repository", "last_release"), "upstream", optional=("archived",))
        archived = body.get("archived", False)
        if not isinstance(archived, bool):
            raise ValueError("upstream.archived: not a boolean")
        try:
            day = date.fromisoformat(text(body["last_release"], _DAY, "upstream.last_release"))
        except ValueError:
            raise ValueError("upstream.last_release: not a day") from None
        return cls(text(body["repository"], _REPOSITORY, "upstream.repository"), day, archived)

    def to_dict(self) -> dict[str, Any]:
        return {"repository": self.repository, "last_release": self.last_release.isoformat(), **({"archived": True} if self.archived else {})}


def maintained(upstream: Upstream | None, today: date, within_days: int) -> bool:
    """Live, and released within `within_days` of `today`. A release dated after `today` is a clock that is behind, not an age."""
    return upstream is not None and not upstream.archived and today - upstream.last_release <= timedelta(days=within_days)
