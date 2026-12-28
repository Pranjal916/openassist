"""A running `bash` call's live tail (`core.agent.livetail`): whole lines only, cleaned, redacted as the stored output is, at most twice a second, and never in what the model reads."""

from __future__ import annotations

import pytest

from core import sandbox
from core.agent import bash as bash_mod
from core.agent import livetail
from core.agent.livetail import LINE_CHARS, TAIL_LINES, LiveTail, clean
from core.sandbox import SandboxResult
from core.security import exec_outcome as exec_outcome_mod
from core.security import metered as metered_mod
from tests.sandbox.fake import FakeSandbox

#: A value with no secret shape at all: only the own-bearer pass (this process's `OPENASSIST_*_TOKEN`) can catch it.
OWN = "q7Zr2Lw9Xc4Vb8Nm1Kp6Jh3Gf5Ds0Aa"
SHAPED = "ghp_" + "Ab3dEf6hIj9lMn2pQr5tUv8x"


def test_the_agent_rate_limits_and_never_sends_the_same_tail_twice(monkeypatch):
    sent = []
    monkeypatch.setattr(metered_mod, "_LIVE_PROGRESS", lambda *a: sent.append(a))
    now = [10.0]
    tail = LiveTail("t", "s", clock=lambda: now[0])
    tail(b"a\n", 2, 1)
    tail(b"a\nb\n", 4, 2)                     # inside the interval
    now[0] += livetail.EVERY_S
    tail(b"a\nb\n", 4, 2)
    now[0] += livetail.EVERY_S
    tail(b"a\nb\nhalf", 8, 2)                 # only the held half line is new: the same tail
    assert sent == [("t", "s", ["a"], 1, 2), ("t", "s", ["a", "b"], 2, 4)]


@pytest.fixture
def frames(monkeypatch):
    """Every `tool_progress` the call tells, in order, with no rate limit, so each scripted snapshot becomes a frame."""
    told = []
    monkeypatch.setattr(metered_mod, "_LIVE_PROGRESS", lambda *a: told.append(a))
    monkeypatch.setattr(livetail, "EVERY_S", 0.0)
    monkeypatch.setattr(exec_outcome_mod, "report_exec_outcome", lambda **_kw: None)
    monkeypatch.setenv("OPENASSIST_LIVETEST_TOKEN", OWN)
    return told


def _drive(monkeypatch, progress, final="final line\n"):
    fake = FakeSandbox(SandboxResult(0, final, "ok", nonce="n"), progress=progress)
    monkeypatch.setattr(sandbox, "current", lambda **_kw: fake)
    return bash_mod._bash({"command": "make"}, wall_s=30, trace_id="t1", span_id="s1", ticket="k")


def test_a_planted_secret_never_appears_in_any_frame(monkeypatch, frames):
    """The secrets arrive whole, cut by the window's leading edge, and half-printed at its trailing one: no frame holds any piece of either."""
    whole = f"step 1\nexport GH={SHAPED}\nAuthorization: Bearer {OWN}\nraw {OWN}\n".encode()
    led = f"{SHAPED[6:]} tail of the cut line\nstep 2\n".encode()
    trailing = f"step 3\nprinting ghp_{SHAPED[4:12]}".encode()
    result = _drive(monkeypatch, [(whole, len(whole), 4), (led, 10_000, 90), (trailing, len(trailing), 91)])
    assert len(frames) == 3
    text = repr(frames)
    for piece in (SHAPED, SHAPED[6:], SHAPED[4:12], OWN, OWN[:12]):
        assert piece not in text, piece
    assert frames[0][2][0] == "step 1" and "[redacted]" in frames[0][2][1]
    assert frames[1][2] == ["step 2"] and frames[2][2] == ["step 3"]
    assert result.reason is None


#: a shape that matches across a newline, its name in the head the window cut.
SPLIT = b"x" * 5000 + b"\nDB password:\n  Zq9vLr7TtW2pKs8m\nmore\n"


@pytest.mark.parametrize("cut", range(len(SPLIT) - 60, len(SPLIT) - 5))
def test_a_secret_whose_name_the_window_cut_never_reaches_a_frame(cut):
    shown = clean(SPLIT[cut:], len(SPLIT))
    assert not any("Zq9vLr7TtW2pKs8m" in line for line in shown), (cut, shown)


def test_a_tail_reads_each_snapshot_with_the_one_before_so_a_name_is_seen_whole(monkeypatch):
    """A secret whose name straddles two snapshots is still redacted."""
    sent = []
    monkeypatch.setattr(metered_mod, "_LIVE_PROGRESS", lambda *a: sent.append(a))
    now = [10.0]
    tail = LiveTail("t", "s", clock=lambda: now[0])
    stream = b"a\nb\nc\nd\ne\nDB password:\n  Zq9vLr7TtW2pKs8m\nmore\n"
    first = stream.index(b"password:") + 4                              # the first snapshot ends inside the name
    tail(stream[:first], first, 5)
    now[0] += livetail.EVERY_S
    tail(stream[first - 3:], len(stream), 8)                            # the runner's window now starts inside the name too
    assert not any("Zq9vLr7TtW2pKs8m" in line for frame in sent for line in frame[2]), sent
    assert sent[-1][2] == ["a", "b", "c", "d", "e", "DB [redacted]", "more"], "the carried head lets the shape see the name, so the line is shown redacted"


@pytest.mark.parametrize("value", [b"Authorization\n:\n\"Basic\nZq9vLr7TtW2pKs8m", b"Bearer\n  Zq9vLr7TtW2pKs8mAb", b"--user\n bob:Zq9vLr7TtW2pKs8m"])
def test_every_shape_that_spans_lines_is_held_back_wherever_the_window_starts(value):
    """Every secret shape that spans lines is held back wherever the window starts."""
    stream = b"x" * 5000 + b"\n" + value + b"\nmore\nand more\n"
    for cut in range(len(stream) - len(value) - 30, len(stream) - 5):
        assert not any("Zq9vLr7TtW2pKs8m" in line for line in clean(stream[cut:], len(stream))), (value, cut)


def test_lines_are_cut_and_only_the_last_forty_kept():
    """A tail line is cut at its cap and only the last lines are kept."""
    long = b"y" * (LINE_CHARS + 50) + b"\n"
    many = b"".join(f"n{i}\n".encode() for i in range(100))
    assert clean(long, total=len(long)) == ["y" * LINE_CHARS + "…"]
    kept = clean(many, total=len(many))
    assert len(kept) == TAIL_LINES and kept[-1] == "n99" and kept[0] == f"n{100 - TAIL_LINES}"


def test_the_model_sees_only_the_final_output(monkeypatch, frames):
    """The model reads only the final output, never the live tail."""
    seen = b"only on the page\n"
    result = _drive(monkeypatch, [(seen, len(seen), 1)], final="the record\n")
    assert frames and frames[0][2] == ["only on the page"]
    assert result.text == "exit 0\nthe record\n" and "only on the page" not in result.text
