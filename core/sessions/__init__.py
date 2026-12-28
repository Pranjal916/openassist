"""Conversations: the rows a session and its messages live in, and the data derived from them.

Modules: `store` (row lifecycle and cost), `blocks` (the transcript replayed next turn), `clean` (Start
clean), `compacthistory` (replay with no transcript), `titles`, `transcript` (a stored turn's reasoning and
work), `images` (what the owner sends besides words), `filings` and `moderecord` (the console's own space and mode records, which the agent cannot write) and
`automation` (machine-started chats, kept out of memory). Not rendering (`core.views.surfaces`) or a run's lifecycle
(`core.agent.loop`, `core.runs`).
"""

__all__ = ["automation", "blocks", "clean", "filings", "images", "moderecord", "rail", "store", "titles", "transcript"]
