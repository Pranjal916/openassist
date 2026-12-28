# core.surfaces

Read models a screen consumes — what a human actually looks at. Does not own a
conversation's own rows (`core.sessions`) or a run's record (`core.runs`).

- `activity/` — one answer to "what is happening, and what does it want from me?"
- `live.py` — the one SSE watcher every tab subscribes to
- `ui.py` — mission control's shell over the built bundle
- `folders.py` — a place to put conversations
- `plainspeak.py` — a failure, said in this product's own voice

**Tests:** `tests/surfaces/test_activity.py`, `tests/contract/test_stream_frame_lockstep.py`,
`tests/contract/test_ui_contract.py`, `tests/surfaces/test_live.py`.

**Longer narrative:** `docs/specs/6-interface.md`
