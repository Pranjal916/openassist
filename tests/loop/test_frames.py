"""The frames — what a client learns, and the two numbers it used to invent."""

from __future__ import annotations

from core.agent.loop import frames


def _fake_route(**caps):
    from core.types import Caps

    class Route:
        ns, tier, adapter, model = "work", "cheap", "ollama", "qwen3.8"
        rules_fired = ("local-first",)
        allowed, reason, local_only = True, "", True

    route = Route()
    route.caps = Caps(**caps)
    return route


class _FakeSpec:
    goal = "count the states"


def test_the_routed_frame_carries_the_model_and_lane_the_panel_reads():
    """WHAT THE PANEL RENDERS, AND THE ONE THING IT COULD NOT SAY."""
    frame = frames.routed_frame(_FakeSpec(), _fake_route(), 1)
    assert frame["model"], "the routed frame named no model, so the inspector says 'deciding…' for the whole turn"
    assert frame["adapter"], "the routed frame named no lane"


def test_the_routed_frame_carries_the_ceilings_the_run_is_actually_under():
    """The denominator of every fraction the chat draws, and it is not guessable."""
    frame = frames.routed_frame(
        _FakeSpec(), _fake_route(max_tokens=600_000, max_tool_calls=75,
                                 max_wall_clock_s=900.0))
    assert frame["cap_max_tokens"] == 600_000
    assert frame["cap_max_tool_calls"] == 75
    assert frame["cap_max_wall_s"] == 900.0


def test_the_routed_frame_carries_the_start_the_rest_of_the_product_uses():
    """One clock."""
    frame = frames.routed_frame(_FakeSpec(), _fake_route(), 1_788_000_000_000)
    assert frame["started_ts"] == 1_788_000_000_000
    assert frame["steps_before"] == 0, "a fresh run starts its step numbering at zero"


def test_a_tool_call_frame_says_what_the_tool_was_ASKED_to_do():
    """A trace that says `Bash` and nothing else has reported that work happened, not what it was."""
    from core.types import Event

    quiet = frames.span_frame(Event(trace_id="t", span_id="s", kind="tool_call", tool="Bash"))
    loud = frames.span_frame(Event(trace_id="t", span_id="s", kind="tool_call", tool="Bash",
                                   input_summary="rg -n budget core/agent/loop"))
    assert "input_summary" not in quiet
    assert loud["input_summary"] == "rg -n budget core/agent/loop"


def test_where_a_span_ran_is_carried_and_never_re_derived():
    """`local` is a ROUTING fact the server already holds."""
    from core.types import Event

    here = frames.span_frame(Event(trace_id="t", span_id="s", kind="model_call",
                                   provider="ollama-local", model="qwen3.8", on_machine=True))
    away = frames.span_frame(Event(trace_id="t", span_id="s", kind="model_call",
                                   provider="anthropic", model="claude-opus-5", on_machine=False))
    unsaid = frames.span_frame(Event(trace_id="t", span_id="s", kind="model_call",
                                     provider="ollama-local", model="qwen3.8"))
    assert here["local"] is True
    assert away["local"] is False
    assert "local" not in unsaid, "the recorded fact decides, not the slug: a row that recorded nothing is not Stayed"


def test_a_model_that_hides_its_reasoning_says_so_on_the_routed_frame():
    """The owner asked twice why the thinking was not visible."""
    assert frames.reasoning_visibility("claude-opus-5-20260101") == "private"
    assert frames.reasoning_visibility("qwen3.8:latest") == "shown"
    assert frames.reasoning_visibility(None) == "shown"


def test_the_control_planes_own_streams_are_captioned_and_the_answer_is_not():
    """Two kinds of stream, and conflating them would put the compiler's JSON in the transcript."""
    from core.security import metered

    answer = frames.delta_frame(metered.ANSWER, "answer", "b1", "forty")
    machinery = frames.delta_frame("critic", "answer", "b2", '{"goal":')
    assert "says" not in answer
    assert machinery["says"] and machinery["says"] != "critic"


def test_runbus_re_exports_every_name_frames_publishes():
    """`core/agent/loop/frames.py` says `runbus` re-exports every name so nothing that imported them had to change."""
    from core.agent.loop import runbus

    missing = [name for name in frames.__all__ if not hasattr(runbus, name)]
    assert not missing, f'frames promises runbus re-exports every name, but these stayed behind: {missing}'
    for name in frames.__all__:
        assert getattr(runbus, name) is getattr(frames, name), f'runbus.{name} is not the frames object'


def test_a_tool_calls_own_output_survives_a_purpose():
    from core.types import Event

    row = Event(trace_id="t", span_id="s", kind="tool_call", tool="Bash", says="real tool output")
    assert frames.span_frame(row, purpose="critic")["says"] == "real tool output"


def test_the_tool_started_frame_names_the_run_the_call_the_tool_and_the_plugin_whose_room_it_goes_to():
    plugin = frames.tool_started_frame("t1", "c1", "mcp__gmail__search_messages")
    assert {k: plugin[k] for k in ("trace_id", "span_id", "tool", "plugin")} == {"trace_id": "t1", "span_id": "c1", "tool": "mcp__gmail__search_messages", "plugin": "gmail"}
    assert isinstance(plugin["ts"], int)
    assert frames.tool_started_frame("t1", "c2", "bash")["plugin"] is None


def test_the_tool_started_frame_says_the_calls_one_line_so_a_helper_shows_the_command_it_is_running():
    assert frames.tool_started_frame("t1", "c1", "bash", "sleep 40; uptime")["summary"] == "sleep 40; uptime"
    assert frames.tool_started_frame("t1", "c1", "bash")["summary"] == ""


def test_the_tool_settled_frame_names_the_run_and_the_call_that_will_not_run_and_is_a_turn_frame():
    settled = frames.tool_settled_frame("t1", "c1")
    assert {k: settled[k] for k in ("trace_id", "span_id")} == {"trace_id": "t1", "span_id": "c1"} and isinstance(settled["ts"], int)
    assert "tool_settled" in frames.TURN_FRAMES
