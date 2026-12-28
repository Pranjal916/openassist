"""`capped` (docs/specs/compaction-v2.md, "Inline cap at return time"): a command's output is kept to
a mebibyte less 8 KiB, and beyond that its first and last half of that, because a failure prints
at the end. What the model is shown of it is `core.compaction.domain.inline`'s business.
"""

from __future__ import annotations

from core.sandbox.runner.protocol import MAX_OUTPUT_BYTES, capped

HALF = MAX_OUTPUT_BYTES // 2


def test_the_runner_keeps_a_mebibyte_less_a_margin_so_every_byte_the_model_sees_reaches_the_sentinel():
    """The sentinel is told what a shell command returned in chunks, cut at `READ_MAX_BYTES` (`core.security.turn.read_chunks`)."""
    from core.security.turn import READ_MAX_BYTES

    assert MAX_OUTPUT_BYTES == 1024 * 1024 - 8 * 1024
    longest = capped(b"x" * (3 * MAX_OUTPUT_BYTES)).encode()
    assert len(longest) + len("timed out after 600s\n") + 1_024 <= READ_MAX_BYTES, "the capped answer, its first line and a margin fit one read post"


def test_output_that_fits_is_kept_whole():
    raw = b"line\n" * 100_000                                    # 500,000 bytes
    assert capped(raw) == raw.decode()
    assert capped(b"x" * MAX_OUTPUT_BYTES) == "x" * MAX_OUTPUT_BYTES


def test_output_past_the_cap_keeps_both_ends_and_says_how_much_is_missing():
    raw = b"HEAD" + b"x" * (3 * MAX_OUTPUT_BYTES) + b"Traceback: the real error is last"
    text = capped(raw)
    assert text.startswith("HEAD") and text.endswith("Traceback: the real error is last")
    assert f"{len(raw) - 2 * HALF:,} bytes" in text and "not kept" in text
    assert len(text.encode()) < MAX_OUTPUT_BYTES + 200


def test_a_multibyte_character_cut_by_the_ends_does_not_break_the_decode():
    raw = ("é" * MAX_OUTPUT_BYTES).encode()                     # two bytes each, so an end can land in the middle of one
    text = capped(raw)
    assert text.startswith("é") and text.endswith("é") and "not kept" in text
