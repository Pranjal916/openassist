package policy

import (
	"path/filepath"
	"slices"
	"strings"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/paths"
	"openassist/gateway/internal/shell"
)

// isMutating reports whether an allowed call changed something on this machine. It is a tag
// on the audit record, never an authorization: everything it looks at is already allowed.
func isMutating(c ToolCall, p *Policy, fx []v1.Effect) bool {
	for _, t := range p.IrreversibleTools {
		if t == c.Tool {
			return true // a write that reached the final allow is a scratch write — still a write
		}
	}
	if cmd, ok := commandLine(fx); ok {
		return shell.IsIrreversible(cmd, p.AuditedBash)
	}
	return false
}

// The tools that reach the brain's write primitive: read the file, verify the sha, write a
// temp file, rename, refuse on divergence. A name earns a place by honouring that contract end
// to end, which is what makes the write reversible. They are Go constants, not config: which
// acts deserve a human is the owner's judgement in policy.json, but which code path honours
// compare-and-swap is a fact about our source, and a configurable list would let one line of
// JSON re-open the bypass this rail closes.
const (
	safeWriteToolName  = "edit_note"
	writeNoteToolName  = "write_note"
	deleteNoteToolName = "delete_note"
	moveNoteToolName   = "move_note"
	// memoryWriteToolName is the room's one memory write: a claim appended to today's note
	// through the write primitive, naming no path of its own.
	memoryWriteToolName = "memory_write"
	// memoryEditHeadToolName is the one held write to `MEMORY.md`: replace or strike a live
	// claim through `folder.write`/`folder.supersede`, exactly as the owner's own hand would.
	memoryEditHeadToolName = "memory_edit_head"
)

// localStateToolName is the self-state read, called in-process. A redirection must name a tool
// the reader has, so the refusal names this one and nothing else.
const localStateToolName = "system_state"

// The two spellings of the fetch tool: the shell-network refusal names the route to take
// instead, and it cannot know which harness is reading it. `web_fetch` is the arm this
// gateway performs; `WebFetch` is the name a harness's own fetch goes by.
const (
	localFetchToolName = "web_fetch"
	cloudFetchToolName = "WebFetch"
)

// SourceToolName is the download this gateway performs (`fetch_source`): one GET of a repo tarball, a wheel or an npm tarball, held to
// `outbound.SourceHosts` by the dispatcher and by the edge, and a read of outside content like a page.
const SourceToolName = "fetch_source"

// SearchToolName is the search this gateway performs itself: a query and nothing else,
// sent to `tool_hosts.web_search`. Exported for the dispatcher, which picks its arm by it.
const SearchToolName = "web_search"

// RegistrySearchToolName is the plugin install's search of the MCP registry by name: a GET whose query is the owner's words, which
// only the `plugin-install` job's row admits, in the one shape it names (`jobEgressDecision`). `effects` keeps an unexported copy.
const RegistrySearchToolName = "registry_search"

// isSafeWriteTool reports whether a tool reaches the brain's write primitive. The read-only
// tools are deliberately absent: a name here claims honouring compare-and-swap, not
// harmlessness.
func isSafeWriteTool(tool string) bool {
	switch tool {
	case safeWriteToolName, deleteNoteToolName, moveNoteToolName, writeNoteToolName,
		memoryWriteToolName, memoryEditHeadToolName:
		return true
	}
	return false
}

// isBrainWrite reports whether this call writes to a readable path inside a brain the run was
// granted, and names the path. False when the tool does not write, writes to scratch, or has
// no readable path, which falls through to the attention rail (`write_note` carries no path).
// Every granted brain is a brain, not only the run's own namespace.
func isBrainWrite(c ToolCall, p *Policy, fx []v1.Effect) (string, bool) {
	brainRoot, _ := grantedRoots(p, c)
	brainRoots := brainsOnly(p, c)

	for _, e := range writeEffects(fx) {
		if e.Path == "" {
			continue
		}
		// Raw and resolved: true here means stop, so asking twice can only stop more. A scratch entry
		// that is really a link into a brain is a brain write however it is spelled.
		candidate := p.resolveEffectPath(e, brainRoot, c.Cwd)
		if touchesAfterResolve(candidate, brainRoot, brainRoots) {
			return e.Path, true
		}
	}
	// A shell line whose writes cannot all be read (the reader gave up on its nesting or parallel's budget, or it does not parse: `strace sem` x9 `cp a NOTE`) is asked, and an ask
	// is one tap from the overwrite this rail refuses. So its words are also asked whether one names a brain note (shell.WriteTargets reads an unread line word by word, as the
	// self-write rail does). Only this refusal reads them: they are not writes the containment rule judges, and they are compared by spelling, not resolved on disk.
	if !slices.ContainsFunc(fx, func(e v1.Effect) bool { return e.Kind == v1.KindFsWrite && e.Certainty == v1.Unknown }) {
		return "", false
	}
	// A line that names no brain by its folder's name and runs in no brain cannot spell a note in one, which spares the reread of a long line that names none.
	cmd := shellCommandOf(fx)
	lower := strings.ToLower(cmd)
	if cmd == "" || !paths.TouchesRoots(c.Cwd, brainRoot, brainRoots) && !slices.ContainsFunc(brainRoots, func(root string) bool {
		return strings.Contains(lower, strings.ToLower(filepath.Base(root)))
	}) {
		return "", false
	}
	for _, target := range shell.WriteTargets(cmd, c.Cwd) {
		if paths.TouchesRoots(target, brainRoot, brainRoots) {
			return target, true
		}
	}
	// A destination written after a move this reader cannot place (anything but a move below the cwd) is left out of the targets, so a line that moves into a brain and writes where it cannot be placed
	// (`cd BRAIN/work && strace sem … cp a note.md`) is taken to write there.
	for _, dir := range shell.DirectoriesEntered(cmd, c.Cwd) {
		if paths.TouchesRoots(dir, brainRoot, brainRoots) {
			return dir, true
		}
	}
	return "", false
}
