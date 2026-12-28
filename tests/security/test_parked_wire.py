"""What the agent's gateway client says about a task's occurrence (docs/specs/park-resume.md, "What
can park").
"""

from __future__ import annotations

from core.security import gateway_client as g

COMMON = dict(span_id="s", ns="work", tool="mcp__mail__create_draft", tool_input={"to": "sam@example.com"})


def test_a_task_occurrence_does_not_say_unattended_in_its_body():
    body = g._request_body(trace_id="task-leg:abc", unattended=True, **COMMON)
    assert "unattended" not in body


def test_every_other_run_still_says_it():
    for trace in ("space-watch:homelab:hosts:abc", "plain-trace", "job-1"):
        assert g._request_body(trace_id=trace, unattended=True, **COMMON)["unattended"] is True, trace


def test_an_attended_run_never_says_it():
    assert "unattended" not in g._request_body(trace_id="plain-trace", unattended=False, **COMMON)
