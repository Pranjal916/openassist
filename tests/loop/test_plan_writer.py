"""Plan mode writes the plan: the card holds the model's steps, not the prompt's own lines."""
from __future__ import annotations

import asyncio
import json
from dataclasses import replace

import pytest

from core.agent import toolbox as tools_mod
from core.inference import router as router_mod
from core.inference.model import ChatResult, ToolCall
from core.agent.loop import mode as mode_mod
from core.agent.loop import plan as plan_mod
from core.agent.loop import run as run_mod
from core.agent.loop.outcome import RunRequest
from core.inference.router import Policy
from core.runs.record import ToolResult
from core.types import Context, TaskSpec
from tests.doubles import use_scripted_model

PROMPT = "tidy my notes"
PLAN = ("1. list the notes that were not filed this week\n"
        "2. group them by the folder they belong in\n"
        "3. move each group | asks: writes to your notes")


class Planner:
    """A model that answers each call from `replies` (text, or text plus tool calls) and
    records the tool names it was offered."""

    provider = "ollama-local"

    def __init__(self, *replies):
        self.replies = [r if isinstance(r, tuple) else (r, ()) for r in replies]
        self.offered = []
        self.briefs = []

    def chat(self, messages, *, model, tools=None, **_):
        self.offered.append({t["function"]["name"] for t in tools or ()})
        self.briefs.append(" ".join(str(m.get("content", "")) for m in messages if isinstance(m, dict)))
        text, calls = self.replies.pop(0) if self.replies else ("", ())
        return ChatResult(
            text=text, model=model, provider=self.provider, tokens_in=40, tokens_out=12,
            tool_calls=tuple(ToolCall(id=f"c{i}", name=n, arguments=a)
                             for i, (n, a) in enumerate(calls)))


@pytest.fixture
def model(db, monkeypatch):
    made = Planner(PLAN)
    use_scripted_model(monkeypatch, lambda: made)
    return made


def _go(db, **fields):
    return asyncio.run(run_mod.execute_task(
        db, RunRequest(text=PROMPT, interactive=True, **fields)))


def _stored(db, trace):
    return json.loads(db.execute("SELECT compiled_spec FROM runs WHERE trace_id = ?",
                                 (trace,)).fetchone()[0])


def test_a_plan_mode_turn_holds_steps_the_model_wrote(db, model):
    outcome = _go(db, mode="plan")

    assert outcome.status == "needs_spec"
    steps = outcome.spec.to_dict()["steps"]
    assert [s["text"] for s in steps] == [
        "list the notes that were not filed this week",
        "group them by the folder they belong in", "move each group"]
    assert all(s["text"] not in PROMPT for s in steps), "the plan is not the prompt's own lines"
    assert [s["asks"] for s in steps] == ["", "", "writes to your notes"]
    assert _stored(db, outcome.trace_id)["steps"] == steps, "the run's row carries the same plan"
    assert outcome.spec.goal == PROMPT, "what Approve sends is still the owner's words"


def test_the_planning_leg_is_offered_no_write_tool(db, model):
    _go(db, mode="plan")

    [offered] = model.offered
    assert offered and offered <= mode_mod.READ_ONLY
    assert not offered & (set(tools_mod.tool_names()) - mode_mod.READ_ONLY)


def test_a_write_the_model_asks_for_anyway_is_refused_and_never_runs(db, monkeypatch):
    ran = []
    monkeypatch.setattr(tools_mod, "perform",
                        lambda name, *a, **k: ran.append(name) or ToolResult("ran"))
    made = Planner(("", [("memory_write", {"path": "x.md", "content": "y"})]), PLAN)
    use_scripted_model(monkeypatch, lambda: made)

    outcome = _go(db, mode="plan")

    assert ran == [] and len(outcome.spec.steps) == 3
    assert db.execute("SELECT COUNT(*) FROM approvals WHERE trace_id = ?",
                      (outcome.trace_id,)).fetchone()[0] == 0, "nothing was filed for a tap"


@pytest.mark.parametrize("fields", [{}, {"mode": "act"}, {"mode": "ask"}])
def test_ask_and_act_turns_run_no_planning_leg_and_file_no_plan(db, model, monkeypatch, fields):
    async def answers(*args, **kwargs):
        return "ok", "done", 1

    monkeypatch.setattr(run_mod, "execute_provider", answers)

    outcome = _go(db, **fields)

    assert outcome.status == "ok" and model.offered == []
    assert outcome.spec.steps == () and _stored(db, outcome.trace_id)["steps"] == []


@pytest.mark.parametrize("answer", ["", "I would just do it.", "Sure! Here is a plan:\n- one"])
def test_an_answer_that_does_not_parse_leaves_the_goal_alone(db, monkeypatch, answer):
    use_scripted_model(monkeypatch, lambda: Planner(answer))

    outcome = _go(db, mode="plan")

    assert outcome.status == "needs_spec" and outcome.spec.steps == ()
    assert outcome.spec.goal == PROMPT and _stored(db, outcome.trace_id)["steps"] == []


def test_a_model_that_cannot_be_reached_leaves_the_goal_alone(db, monkeypatch):
    use_scripted_model(monkeypatch, lambda: None)

    outcome = _go(db, mode="plan")

    assert outcome.status == "needs_spec" and outcome.spec.steps == ()


def test_the_planning_leg_is_gone_and_the_steps_with_it(db, model, monkeypatch):
    async def none_written(conn, request, spec, *rest):
        return spec

    monkeypatch.setattr(plan_mod, "write_plan", none_written)

    assert _go(db, mode="plan").spec.steps == ()


def test_the_legs_cost_is_on_the_turn(db, model):
    outcome = _go(db, mode="plan")

    spent = db.execute("SELECT COALESCE(SUM(tokens_in + tokens_out), 0) FROM events "
                       "WHERE trace_id = ?", (outcome.trace_id,)).fetchone()[0]
    assert spent == 52, "the planning call's tokens are rows of this run"


def test_the_leg_runs_on_the_route_the_turn_has_whatever_rules_it_carries(db, monkeypatch):
    sent = []

    async def execute(*args, **kwargs):
        sent.append(1)
        return "ok", PLAN, 1

    monkeypatch.setattr(plan_mod.executors_mod, "execute_provider", execute)
    spec = TaskSpec(goal=PROMPT, raw=PROMPT)
    route = router_mod.route(spec, policy=Policy(chain=(("openai", "gpt-5"),)))
    assert route.rules_fired == ("chain(openai/gpt-5)",)
    odd = replace(route, rules_fired=(*route.rules_fired, "cloud-ask-needs-grant"))

    planned = asyncio.run(plan_mod.write_plan(
        db, RunRequest(text=PROMPT), spec, odd, Context(trace_id="t-plan"), None))

    assert len(sent) == 1 and len(planned.steps) == 3


def test_the_steps_are_read_from_a_numbered_list_only():
    steps = plan_mod.parse_steps("Plan:\n1) **read** the folder\n2. send it · leaves this "
                                 "machine, will ask\nnot a step\n3. done | asks")

    assert steps == (
        {"text": "read the folder", "asks": ""},
        {"text": "send it", "asks": "leaves this machine"},
        {"text": "done", "asks": "needs your tap"})


def test_a_bare_will_ask_marker_is_not_left_in_the_step_text():
    assert plan_mod.parse_steps("1. Delete old notes | will ask") == (
        {"text": "Delete old notes", "asks": "needs your tap"},)


def test_a_step_names_only_the_tools_the_turn_is_offered():
    known = frozenset({"memory_search", "mcp__filesystem__read_text_file"})
    steps = plan_mod.parse_steps(
        "1. look it up | tools: `memory_search`, invented_tool, memory_search\n"
        "2. read the file | tools: mcp__filesystem__read_text_file | asks: opens a file\n"
        "3. say so | tools: not_offered", known)

    assert steps == (
        {"text": "look it up", "asks": "", "tools": ["memory_search"]},
        {"text": "read the file", "asks": "opens a file", "tools": ["mcp__filesystem__read_text_file"]},
        {"text": "say so", "asks": ""})


def test_a_plan_names_no_tool_when_the_turn_offered_none_to_name():
    assert plan_mod.parse_steps("1. look it up | tools: memory_search") == (
        {"text": "look it up", "asks": ""},)


def test_the_brief_lists_the_offered_names_and_the_card_gets_the_real_ones(db, monkeypatch):
    made = Planner("1. look in the notes | tools: memory_search, not_a_tool\n2. say what was found")
    use_scripted_model(monkeypatch, lambda: made)

    outcome = _go(db, mode="plan")

    told = made.briefs[0].split("from this list, exactly as written: ")[1].split("\n")[0].split(", ")
    assert "memory_search" in told and "not_a_tool" not in told, "the model is told which names it may use"
    assert outcome.spec.to_dict()["steps"] == [
        {"text": "look in the notes", "asks": "", "tools": ["memory_search"]},
        {"text": "say what was found", "asks": ""}]
    assert _stored(db, outcome.trace_id)["steps"] == outcome.spec.to_dict()["steps"]


@pytest.mark.parametrize("line, asks, tools", [
    ("1. Edit cfg | tools: write_file · asks: write", "write", ["write_file"]),
    ("1. Edit cfg | tools: write_file, will ask", "needs your tap", ["write_file"]),
    ("1. Edit cfg | asks: write | tools: write_file", "write", ["write_file"]),
    ("1. Edit cfg | tools: write_file | asks: write", "write", ["write_file"]),
    ("1. Edit cfg | tools: write_file", "", ["write_file"]),
])
def test_an_ask_is_never_lost_to_the_tools_beside_it_in_either_order(line, asks, tools):
    [step] = plan_mod.parse_steps(line, frozenset({"write_file", "read_file"}))
    assert (step["text"], step["asks"], step.get("tools")) == ("Edit cfg", asks, tools)


def test_an_ask_reason_is_one_short_line_the_card_can_hold():
    [step] = plan_mod.parse_steps("1. Move them | asks: " + "because the files are the owner's and cannot be put back " * 4)
    assert len(step["asks"]) <= plan_mod._WHY_CHARS and step["asks"].endswith("…")
    [short] = plan_mod.parse_steps("1. Move them | asks: writes to your notes")
    assert short["asks"] == "writes to your notes"


def test_a_line_that_opens_with_its_tools_is_not_drawn_as_the_tool_list():
    """A small model writes `1. tools: a, b | asks: why`: the step's words were the tool list, and the reason it gave was drawn as an amber ask on a read."""
    known = frozenset({"mcp__filesystem__list_directory", "mcp__filesystem__read_text_file"})
    reads = known
    steps = plan_mod.parse_steps(
        "1. tools: mcp__filesystem__list_directory | asks: to identify text files in /mnt/docs\n"
        "2. tools: mcp__filesystem__read_text_file | asks: to read and summarise each file", known, reads)
    assert steps == (
        {"text": "To identify text files in /mnt/docs", "asks": "", "tools": ["mcp__filesystem__list_directory"]},
        {"text": "To read and summarise each file", "asks": "", "tools": ["mcp__filesystem__read_text_file"]})


def test_a_step_of_reads_asks_nobody_whatever_the_model_wrote_and_a_write_keeps_its_ask():
    """An ask is the model's claim; the plugin's spec says which of its tools only read."""
    known = frozenset({"mcp__filesystem__read_text_file", "mcp__filesystem__write_file"})
    reads = frozenset({"mcp__filesystem__read_text_file"})
    steps = plan_mod.parse_steps(
        "1. read the notes | tools: mcp__filesystem__read_text_file | asks: opens a file\n"
        "2. save the summary | tools: mcp__filesystem__write_file | asks: writes a file\n"
        "3. tools: mcp__filesystem__write_file | asks: writes the summary to the notes", known, reads)
    assert [(s["text"], s["asks"]) for s in steps] == [
        ("read the notes", ""), ("save the summary", "writes a file"), ("Use write file", "writes the summary to the notes")]


def test_the_plan_leg_tells_the_parser_which_tools_only_read(db, monkeypatch):
    made = Planner("1. look in the notes | tools: memory_search | asks: reads the notes\n2. write it up | tools: memory_write | asks: writes")
    use_scripted_model(monkeypatch, lambda: made)

    outcome = _go(db, mode="plan")

    steps = outcome.spec.to_dict()["steps"]
    assert steps[0]["asks"] == "", "memory_search only reads, so it asks nobody"
    assert steps[1]["asks"] == "writes", "a tool that is not a read keeps what the model said"


def test_a_sealed_read_set_to_ask_keeps_its_ask_because_the_run_still_cards():
    """`Attached.unasked_reads` is the spec's reads at the owner's Allow; a read at Ask is a card whatever the tool does (`rules_impl.go`), so the plan says it asks."""
    from types import SimpleNamespace

    from core.plugins.domain.settings import Posture
    from core.tools import mcp as mcptools

    held = SimpleNamespace(settings=SimpleNamespace(tools=(("search", Posture.ASK), ("list", Posture.ALLOW), ("read_file", Posture.OFF))))
    assert mcptools._at_allow(frozenset({"search", "list", "read_file", "unset"}), held) == frozenset({"list"})

    known = frozenset({"mcp__mail__search", "mcp__mail__list"})
    unasked = frozenset({"mcp__mail__list"})                 # what `Attached.unasked_reads` holds: `search` is a read at Ask
    steps = plan_mod.parse_steps("1. Search mail | tools: mcp__mail__search | asks: opens a message\n2. List folders | tools: mcp__mail__list | asks: reads the folder list", known, unasked)
    assert [(s["text"], s["asks"]) for s in steps] == [("Search mail", "opens a message"), ("List folders", "")]
