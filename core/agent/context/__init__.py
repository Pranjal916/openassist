"""What a turn is given, and how it is kept small.

`context.py` assembles it — retrieval depth, the memory block, the rest; `memory.py` meets
the memory folder; `persona.py` is who OpenAssist is, `personaform.py` the Persona tab's fields compiled to its note; `skillblock.py`/`sources.py` are a
run's skills and instructions; `turnintent.py` compiles what a turn is from the owner's words. `sections.py` is its tokens by section. What keeps a long conversation small is `core.compaction`.
Does not run the turn itself — a sibling of `core.agent.loop`, which calls here for what to hand the model.
"""

__all__ = [
    "context", "memory", "persona", "personaform",
    "sections", "skillblock", "sources", "turnintent",
]
