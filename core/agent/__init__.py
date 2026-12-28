"""The agent: a turn, the run pipeline around it, the background tasks it starts and what it is given.

`turn.py` is the loop itself; `gate.py` decides what a tool call may do before it runs; `toolbox.py` is admission and
execution; `contract.py` is the loop seam (`LoopAdapter`). `loop/` runs the pipeline around a turn, `subagents/` the
tasks a turn starts, `context/` what a turn is given, `web/` a fetched page made fit for a reader. Does not decide which
model answers (`core.inference`) or keep a conversation inside its window (`core.compaction`). `__all__` is what other
packages import; the rest is the agent's own. Import-free on purpose: consumers import submodules by full path.
"""

__all__ = ["bash", "context", "loop", "prompt", "specs", "subagents", "toolbox", "turn"]
