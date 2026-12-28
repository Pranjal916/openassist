# core.sessions

Conversations: the rows a session and its messages live in, and the data derived from them.
Does not own a screen's rendering of any of this (`core.surfaces`) or a run's own lifecycle
(`core.loop`, `core.runs`).

- `store.py` — create, append, read, delete, cost
- `thread.py` — the message tree: appending a turn, walking the head path, the pause bubble
- `compacthistory.py` — compaction-aware replay of a session's head path
- `spent.py` — what an earlier question's replay leaves out: a steered draft written again
- `titles.py` — what a conversation may be called
- `transcript.py` — what a stored turn carries besides its text
- `outcome.py` — writing a finished run's ending into the conversation it belongs to

**Tests:** `tests/loop/test_conversation_thread.py`, `tests/sessions/test_branching.py`.

**Longer narrative:** none dedicated.
