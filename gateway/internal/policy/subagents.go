package policy

// Background tasks, at the gateway. A background task is an ordinary run with a parent: its own trace and cards, every call decided here
// like any other. The rules are in rules_impl.go.
//
//   - It does not start another (`spawn-nested`).
//   - Its web is not a question: a search and a plain read pass as the conversation's do (egress_asks.go), and what it sends is checked for
//     the owner's private data (private.go). There is no card on its spawn and no grant under its key.

// SpawnToolName is the tool that starts a background task.
const SpawnToolName = "spawn"

// HeavyToolName starts a Heavy group: the owner's question to several read-only helpers at once. Its question is a brief as a spawn's
// task is, so every rule that reads a spawn's brief reads it the same way (isSpawnTool), once for the whole group.
const HeavyToolName = "heavy"

// isSpawnTool reports whether a tool starts background tasks from a brief: `spawn`, or `heavy`.
func isSpawnTool(tool string) bool { return tool == SpawnToolName || tool == HeavyToolName }

// The depth ceiling is `Policy.MaxSubagentDepth` (`max_subagent_depth`): how far below the
// conversation a task may sit, the conversation being depth 0. The agent reads the same key
// (`core/subagents/_shared.py` MAX_DEPTH, pinned by
// `tests/contract/test_subagent_depth_lockstep.py`), so nesting is refused on both sides of
// the door. The key is required, so there is no constant to fall back to.

// isSubagentCall reports whether a call says it belongs to a background task: any parent, or
// a depth other than zero (the conversation's own run). It is read to refuse a spawn, so a
// caller that claims it refuses itself. Both sides of the ceiling are compared:
// `c.Depth >= p.MaxSubagentDepth` alone would pass a negative depth as the conversation's own
// standing.
func (p *Policy) isSubagentCall(c ToolCall) bool {
	return c.Depth < 0 || c.Depth >= p.MaxSubagentDepth || c.ParentTraceID != "" || c.ParentSpanID != ""
}
