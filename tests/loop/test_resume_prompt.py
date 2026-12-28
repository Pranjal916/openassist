"""What to say to a conversation that is being continued after a tap."""

from __future__ import annotations

from dataclasses import dataclass

from core.agent.loop.resume import _resume_prompt


@dataclass
class _Plan:
    kind: str
    task: str
    pending_approval: dict | None = None


TASK = "Correct the month in notes/example.md from October to November."
HELD = {"tool": "edit_note", "input_digest": "example.md",
        "approval_id": "58"}


def test_the_resumed_cloud_turn_says_what_changed_rather_than_asking_again():
    """The exact sentence the model needed and did not get."""
    said = _resume_prompt(_Plan("cloud", TASK, HELD))

    assert said != TASK, 'the resumed turn is the original request verbatim — this IS the defect'
    assert "approved" in said.lower()
    assert "again" in said.lower(), "nothing tells the model to re-attempt the call"


def test_it_names_the_tool_because_go_ahead_is_ambiguous():
    """A paused conversation can be holding more than one thing it wanted to do."""
    said = _resume_prompt(_Plan("cloud", TASK, HELD))
    assert "edit_note" in said, 'the approval is for one specific call and the prompt does not say which'


def test_it_forbids_the_three_things_the_model_actually_did():
    """Not a style preference — a transcript."""
    said = _resume_prompt(_Plan("cloud", TASK, HELD)).lower()
    assert "do not re-plan" in said
    assert "already happened" in said
    assert "read the file" in said


def test_the_original_request_is_carried_as_context_not_as_the_instruction():
    """Dropping it entirely would strand a model that needs to know what this was for."""
    said = _resume_prompt(_Plan("cloud", TASK, HELD))
    assert TASK in said
    assert said.index("approved") < said.index(TASK), 'the original request comes before the news'


def test_the_local_lane_is_untouched():
    """It EXECUTES the approved call — there is no third party to convince, and no prompt."""
    assert _resume_prompt(_Plan("local", TASK, HELD)) == TASK


def test_a_resume_with_nothing_held_falls_back_to_the_task():
    """A run resumed after a cap or a crash was not paused on anything."""
    assert _resume_prompt(_Plan("cloud", TASK, None)) == TASK
    assert _resume_prompt(_Plan("cloud", TASK, {"tool": ""})) == TASK
