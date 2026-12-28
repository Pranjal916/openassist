"""The shell's two markers, spelled the same way by the page and by the journey."""

from __future__ import annotations

from pathlib import Path


def test_the_journey_and_the_templates_spell_the_two_markers_the_same_way():
    """Two files, one pair of strings, and nothing made them agree."""
    from core.views.surfaces import ui as ui_mod

    journey = "".join(p.read_text() for p in (Path(__file__).resolve().parents[2] / "deploy" / "journey").glob("*.py"))

    for marker, where in ((ui_mod.SIGN_IN_MARKER, "the sign-in frame"),
                          (ui_mod.SETUP_MARKER, "the first-run form"),
                          ("id=root", "the shell's mount point")):
        assert marker in journey, (
            f"the journey no longer names {where} as {marker!r} — its walls are asserting "
            f"about a page that does not spell it that way any more")

    # AND THE TEMPLATES REALLY CARRY THEM, so this cannot pass by both sides drifting the
    # same way against a page that has neither.
    assert ui_mod.SIGN_IN_MARKER in ui_mod.sign_in_page()
    assert ui_mod.SIGN_IN_MARKER in ui_mod.sign_in_page(setup=True)
    assert "id=root" in ui_mod.page()
    # The first-run mark is on exactly one door screen; on both, every wall using it answers yes.
    assert ui_mod.SETUP_MARKER in ui_mod.sign_in_page(setup=True)
    assert ui_mod.SETUP_MARKER not in ui_mod.sign_in_page()
