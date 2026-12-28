"""Frontmatter tags: the shapes a `tags:` key takes."""

from __future__ import annotations

import pytest

from datetime import datetime

from core.memory.adapters import store as store_mod

BLOCK = """---
title: "Kubernetes upgrade plan"
created: 2026-06-06 18:58:49
source: ''
tags:
  - kubernetes
  - platform
  - runbook
---

The body.
"""

INLINE = """---
title: Inline shape
tags: [kubernetes, platform]
---

Body.
"""

CSV = """---
title: Comma shape
tags: alpha, beta
---

Body.
"""

BLOCK_COLUMN_ZERO = """---
title: Column-zero block shape
tags:
- kubernetes
- platform
---

Body.
"""


def test_a_block_sequence_of_tags_is_read():
    meta, body = store_mod._parse_frontmatter(BLOCK)
    assert store_mod._tags_of(meta) == ("kubernetes", "platform", "runbook")
    assert meta["title"] == "Kubernetes upgrade plan"
    assert body.strip() == "The body."


def test_a_block_sequence_at_column_zero_is_read():
    """The unindented half: `_SEQ_ITEM` must not demand an indent."""
    meta, _ = store_mod._parse_frontmatter(BLOCK_COLUMN_ZERO)
    assert store_mod._tags_of(meta) == ("kubernetes", "platform")


@pytest.mark.parametrize("raw,expected", [
    (BLOCK, ("kubernetes", "platform", "runbook")),
    (BLOCK_COLUMN_ZERO, ("kubernetes", "platform")),
    (INLINE, ("kubernetes", "platform")),
    (CSV, ("alpha", "beta")),
])
def test_all_four_shapes_reach_the_same_answer(raw, expected):
    """A second parser for the block form would be a second answer to "what are this note's tags"."""
    assert store_mod._tags_of(store_mod._parse_frontmatter(raw)[0]) == expected


def test_a_scalar_key_does_not_absorb_the_line_beneath_it():
    """The guard that makes the fix safe: `seq_key` is set only by a key whose value is EMPTY."""
    raw = '---\ntitle: Real Title\n  - not-a-tag\ntags:\n  - keep\n---\nbody\n'
    meta, _ = store_mod._parse_frontmatter(raw)
    assert meta["title"] == "Real Title"
    assert store_mod._tags_of(meta) == ("keep",)


def test_frontmatter_with_no_tags_is_still_untagged():
    meta, _ = store_mod._parse_frontmatter("---\ntitle: x\n---\nbody\n")
    assert store_mod._tags_of(meta) == ()


def test_a_document_with_no_frontmatter_is_untouched():
    text = "# Heading\n\nbody with a `tags:` word in it\n"
    meta, body = store_mod._parse_frontmatter(text)
    assert meta == {} and body == text


def test_there_is_no_dead_tag_cleaner_with_a_phantom_rationale():
    assert not hasattr(store_mod, "_clean_tags"), "_clean_tags returned without a caller"
    assert not hasattr(store_mod, "MAX_TAGS"), "MAX_TAGS survived without a consumer"


def _ms(iso: str) -> int:
    return int(datetime.fromisoformat(iso).timestamp() * 1000)


def test_a_numeric_utc_offset_is_honoured_not_read_as_utc():
    """`created: 2026-10-14T12:00:00+02:00` must not be sliced to `[:19]` and stamped as noon UTC."""
    assert store_mod._created_of({"created": "2026-10-14T12:00:00+02:00"}) == \
        _ms("2026-10-14T10:00:00+00:00")


def test_a_z_suffix_and_naive_timestamps_stay_utc():
    assert store_mod._created_of({"created": "2026-10-14T12:00:00Z"}) == \
        _ms("2026-10-14T12:00:00+00:00")
    assert store_mod._created_of({"created": "2026-10-14 12:00:00"}) == \
        _ms("2026-10-14T12:00:00+00:00")
    assert store_mod._created_of({"created": "2026-10-14"}) == \
        _ms("2026-10-14T00:00:00+00:00")
    assert store_mod._created_of({"date": "2026-10-14T12:00:00-05:30"}) == \
        _ms("2026-10-14T17:30:00+00:00")


def test_an_unparseable_created_is_still_none():
    assert store_mod._created_of({"created": "sometime last summer"}) is None
    assert store_mod._created_of({}) is None
