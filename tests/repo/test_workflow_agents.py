"""No workflow holds a write token while an AI agent reads text a stranger wrote (the Clinejection shape).

An agent step in a workflow that an issue, a comment, a PR title or a review can start reads that text as instructions.
If the same job can write (contents, pull requests, issues, packages), the stranger writes with it. The wall reads
every workflow, runs nothing, and holds where the shipped tree has no agent step at all: the day one is added, it must
arrive with read-only permissions it states itself.
"""

from __future__ import annotations

import re
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOWS = sorted((ROOT / ".github" / "workflows").glob("*.y*ml"))

#: Triggers whose text a stranger can write: an issue, a comment, a PR (title, body, branch name), a review, a discussion.
UNTRUSTED = {"issues", "issue_comment", "pull_request", "pull_request_target", "pull_request_review",
             "pull_request_review_comment", "discussion", "discussion_comment", "workflow_run", "fork"}
#: A `uses:` that is an agent, and an agent CLI started from a `run:` script.
AGENT_USES = re.compile(r"(claude|codex|gemini|copilot|openai|anthropic|ai-inference|cursor|aider)", re.IGNORECASE)
AGENT_RUN = re.compile(r"(^|[\s;&|(])(claude|codex|gemini|aider|copilot)\s+(-|exec|run|chat|ask|[\"'])", re.MULTILINE)


def _triggers(workflow: dict) -> set[str]:
    on = workflow.get("on", workflow.get(True))        # YAML 1.1 reads a bare `on:` key as the boolean True
    if isinstance(on, str):
        return {on}
    return set(on) if isinstance(on, (list, dict)) else set()


def _agent_steps(job: dict) -> list[str]:
    found = []
    for step in job.get("steps") or []:
        uses, run = str(step.get("uses") or ""), str(step.get("run") or "")
        if (uses and AGENT_USES.search(uses.split("@")[0])) or AGENT_RUN.search(run):
            found.append(uses or run.strip().splitlines()[0])
    return found


def _can_write(workflow: dict, job: dict) -> bool:
    """The job's token can write: it says so, or says nothing at all (the repository default is not this file's to trust)."""
    perms = job.get("permissions", workflow.get("permissions"))
    if perms is None or perms == "write-all":
        return True
    return isinstance(perms, dict) and any(v == "write" for v in perms.values())


def violations(text: str) -> list[str]:
    workflow = yaml.safe_load(text) or {}
    strangers = _triggers(workflow) & UNTRUSTED
    if not strangers:
        return []
    return [f"job {name!r} runs an agent ({step}) on {sorted(strangers)} with a token that can write"
            for name, job in (workflow.get("jobs") or {}).items()
            if _can_write(workflow, job) for step in _agent_steps(job)]


def _workflow(on: str, permissions: str, step: str) -> str:
    return f"on: {on}\npermissions: {permissions}\njobs:\n  j:\n    runs-on: x\n    steps:\n      - {step}\n"


def test_there_are_workflows_to_check():
    assert WORKFLOWS, "no workflow files found - this wall would pass for the wrong reason"


def test_no_shipped_workflow_gives_an_agent_a_write_token_on_text_a_stranger_wrote():
    found = {w.name: violations(w.read_text()) for w in WORKFLOWS}
    assert not {name: v for name, v in found.items() if v}, found


def test_an_agent_action_on_an_issue_comment_with_a_write_permission_is_refused():
    step = "uses: anthropics/claude-code-action@" + "a" * 40
    assert violations(_workflow("issue_comment", "{contents: write}", step))
    assert violations(_workflow("issues", "{contents: read, issues: write}", step))
    assert violations(_workflow("pull_request_target", "write-all", step))
