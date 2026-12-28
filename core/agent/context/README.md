# core.context

What a turn is given. It assembles the turn (retrieval, memory, persona, skills). What keeps a long conversation inside
the window is `core.compaction`. A sibling of `core.loop`, not a leaf under it: the two call each other.

- `context.py` — assembles what a turn is given: retrieval depth, the memory digest, the rest
- `memory.py` — the words a turn's search runs on and the notes a run could see; the loop reaches memory only through `core.memory.door`
- `persona.py` — who OpenAssist is, assembled from what is true
- `personaform.py` — the Persona tab's tone and standing instructions compiled to `PERSONA.md`, and read back from it
- `skillblock.py` / `sources.py` — the skills and instruction sources a run gets
- `turnintent.py` — what a turn is (`kind`, `wants`, `tool_queries`), compiled by rules from the owner's words: whether it searches; stored on the run
- `sections.py` — a call's prompt in tokens by section

**Tests:** `tests/context/`, `tests/compaction/`.

**Longer narrative:** `docs/specs/4-loop.md`, `docs/specs/compaction-v2.md`
