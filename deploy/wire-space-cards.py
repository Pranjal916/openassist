#!/usr/bin/env python3
"""Generate `frontend/tests/fixtures/wire/space-cards.json` — the install card of a space made from each template the build ships.

The card is what `POST /plugins/install` files for `checked:<name>` of a draft space (`core.spaces.app.route.card`), built from the shipped
templates (`config/spaces/templates`) exactly as `SpaceInstalls._entries` makes a draft's entry, so the client's install page is held to the
shape the server really sends: a block with no `columns` (a file widget, a block that waits) is absent of the key, as `Block.to_dict` leaves it.
`tests/spaces/test_card_fixture.py` holds the file to a fresh run, so a change to a template or to the card is a red gate until it is regenerated.

    uv run python deploy/wire-space-cards.py            write the file
    uv run python deploy/wire-space-cards.py --check    print it, write nothing
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
OUT = REPO / "frontend" / "tests" / "fixtures" / "wire" / "space-cards.json"


def build() -> dict[str, dict]:
    from core.spaces.adapters import templates as shipped
    from core.spaces.app.route import card
    from core.spaces.domain.manifest import Entry
    from core.spaces.domain.templates import area_of, instance

    made = shipped.load(REPO / "config" / "spaces" / "templates")
    out: dict[str, dict] = {}
    for template in made.values():
        name = template.space.name
        space = instance(template, name, template.space.title, area_of(name, set(), template.space.area))
        out[template.id] = json.loads(json.dumps(card(Entry(name, space))))
    return out


def render() -> str:
    return json.dumps(build(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main() -> int:
    text = render()
    if "--check" in sys.argv:
        print(text, end="")
        return 0
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(text, encoding="utf-8")
    print(f"  wrote {OUT.relative_to(REPO)} - {len(text.splitlines())} lines")
    return 0


if __name__ == "__main__":
    sys.exit(main())
