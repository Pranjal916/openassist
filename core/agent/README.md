# core.agent

The agent's turn: a model reply, its tool calls, the gate each one passes, and the results
fed back — repeated until the turn stops. `turn.py`'s `AgentLoop` is the implementation;
`contract.py` is the narrow seam (`LoopAdapter`) a second implementation would have to
satisfy, proven by `AgentLoop` satisfying it today.

- `turn.py` — the agent loop itself, for every provider
- `contract.py` — the loop seam: `LoopAdapter` (Protocol)
- `gate.py` — which answer decides one tool call, and where it came from
- `dispatch.py` — the per-call dispatch over one model reply's tool calls
- `parallel.py` — which of a turn's tool calls may run at once
- `messages.py` — turning a model reply into the messages a conversation keeps
- `citations.py` — the `[Source n]` a tool result opens with, so an answer can cite it as `[n]`
- `prompt.py` — what a conversation opens with: identity, tool discipline, skills
- `render.py` — what a model is shown of a gateway call, and why it failed
- `toolbox.py` — the local agent's toolbox
- `bash.py` — `bash`'s own home: the workspace, and the runner-or-host-lane split that
  decides where a command actually executes
- `livetail.py` — a running command's last lines for the page: whole lines, cleaned, redacted as the stored output; never the model's
- `specs.py` — the local tool plane's catalog, as data
- `selfstate.py` — what this install is set to run, in words an agent can use
- `resume.py` — cashing a human's approval before the model is asked anything
- `context_ops.py` — the window, compaction and the system prompt, called from a turn
- `events.py` — a turn's own checkpoints, stop check and `model_call` event

**Tests:** `tests/agent/test_loop.py` proves the seam and `tests/architecture/test_loop_seam.py` holds its width and
its one implementation; most of the suite drives a turn through it
(`test_approval_chain.py`, `test_courier.py`, `test_authored_tasks.py`, and others).

**Longer narrative:** `docs/specs/4-loop.md`
