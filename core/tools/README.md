# core.tools

Tool admission and the catalog of what a model may call. It does not own what a tool does once admitted:
`core.agent.toolbox` runs the built-ins; an `mcp__` tool runs in the plugin's room, through `mcp.py` and
`mcp_session.py` (started on the first call, called on the sentinel's ticket, stopped with the turn). The design is
[2 · Tools](../../docs/specs/2-tools.md); each module's docstring says its job.

Rules for an editor:

- **One tool record** (`registry.Tool`): a plugin's tool is the same record as a built-in, and the loop reads a
  trait off the record, never off the name (`tests/architecture/test_one_tool_registry.py`).
- **A chat is offered only the plugins its space reaches** (`attach(reach=...)`); another space's tool is found only
  through `tool_search`, marked with its space, and called only after the owner's tap (`Attached.away_of`).
- **Folders are checked before the sentinel is asked** (`folders.py`, `Attached.refusal_of`): a write to a
  read-only folder or outside the given ones, and a shell line that names one or runs `find /`, are refused.
- `outputfilter.py` takes one-time codes, sign-in links and long secrets out of text; the MCP session and the mail
  sync both call it.
- `bm25.py` is standard library only; a hit must hold the query's rarest matching word.

Tests: `tests/tools/`, `tests/architecture/test_one_tool_registry.py`, `tests/agent/test_tool_catalog.py`.
