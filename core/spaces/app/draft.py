"""`POST /spaces`: the owner asks for a space from a template and gets the name it will be installed under.

Nothing of the space is written; a draft keeps the template, title and a free name, making `checked:<name>` a
list entry for a day so the plugins' install card brings the space to be. A title an installed space already
wears (renames count, case and spacing do not) is refused; asking again for a live draft returns that draft.
"""

from __future__ import annotations

from collections.abc import Collection, Mapping

from core.spaces.app import listing
from core.spaces.domain.manifest import TITLE_CHARS, Entry
from core.spaces.domain.templates import slug
from core.spaces.ports import Draft, Drafts, Layouts, Spaces, Templates

__all__ = ["RESERVED", "ask"]

#: Names that are page and route addresses beside a space's own, so no space takes one; such a title gets the
#: next free name (`summary-2`). `tests/api/test_space_templates.py` holds each.
RESERVED = frozenset({"new", "templates", "presets", "summary"})


def _same(title: str) -> str:
    """A title as the owner tells two apart: case and the spacing between words do not count."""
    return " ".join(title.split()).casefold()


def _title(raw: object, fallback: str) -> str:
    if raw is None or (isinstance(raw, str) and not raw.strip()):
        return fallback
    if isinstance(raw, str) and len(raw.strip()) <= TITLE_CHARS and raw.strip().isprintable():
        return raw.strip()
    raise ValueError(f"title: one printable line of 1 to {TITLE_CHARS} characters")


def ask(body: object, templates: Templates, drafts: Drafts, store: Spaces, plugins: Collection[str], listed: Mapping[str, Entry], now_ms: int, since_ms: int,
        layouts: Layouts | None = None) -> Draft:
    """The draft kept for `body` (`{"template", "title"?}`); `ValueError` with the owner's sentence otherwise.
    `layouts` reads the owner's renames; first-run presets pass none."""
    if not isinstance(body, Mapping) or any(k not in ("template", "title") for k in body):
        raise ValueError("a space is asked for with a template and, if it has one, a title")
    made = templates.all()
    chosen = body.get("template")
    if not isinstance(chosen, str) or chosen not in made:
        raise ValueError("template: not one of the templates there are")
    template = made[chosen]
    title = _title(body.get("title"), template.space.title)
    drafts.purge(since_ms)
    wanted = _same(title)
    if layouts is not None and (known := next((r["title"] for r in listing.rows(store, layouts) if wanted == _same(r["title"])), None)):
        raise ValueError(f"You already have a space called {known}. Pick another name.")
    for draft in drafts.live(since_ms):
        if draft.template == template.id and _same(draft.title) == wanted:
            return draft
    taken = {item.space.name for item in store.installed()} | set(plugins) | set(listed) | {d.name for d in drafts.live(since_ms)} | RESERVED
    stem = slug(title) or template.id
    for name in (stem, *(f"{stem[:37]}-{n}" for n in range(2, 10))):
        if name and name not in taken:
            draft = Draft(name, template.id, title, now_ms)
            drafts.keep(draft)
            return draft
    raise ValueError("title: every name that makes is taken; choose another")
