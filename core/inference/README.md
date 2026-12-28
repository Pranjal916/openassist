# core.inference

Everything about models: which one answers, its window, what this machine can run, calling it. It runs no loop: a
loop calls in here, never the other way. The design is [1 · Model lane](../../docs/specs/1-model-lane.md);
each module's docstring says its job.

Rules for an editor:

- **`resolve.py` is the one place a model is chosen**: `resolve(role)` for the four roles (chat, background,
  reader, utility), the turn's pick first, then `auto_means` (`autos.py`) when the owner set nothing. No role is
  tied to local or cloud.
- **Provider calls go through the official SDKs pointed at hostd** (`sdk.py`, `sdk_anthropic.py`, `sdk_openai.py`):
  never a hand-written HTTP client, never a key in this process.
- **A Stop shuts the waiting model call's connections** (`cut.py`); `sdk.call` returns the call as stopped.
- **A provider that refused its key (401, 403) is skipped by the chain** until the key or host changes
  (`refusal.py`); a 403 about one model alone is that model's.
- **The window is what the machine really holds**: `daemon.py` reads the context of each model the on-machine
  Ollama has loaded and lowers what `window.py` trusts.

Tests: `tests/inference/`, `tests/config/test_dial.py`, and the tests that script a call through `core.inference.model`.
