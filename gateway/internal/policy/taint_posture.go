package policy

import (
	gopath "path"
	"strings"
)

// memoryTaintTools are the taint sources whose read is the owner's own memory folder, as against
// the outside world: every other source (`taintSourceFor`) is the internet or something that came
// from it — a page, a search engine, an MCP server, a shell, a skill from elsewhere.
var memoryTaintTools = map[string]bool{"memory_read": true, "memory_search": true}

// PostureOf says which kinds of untrusted read `trace` has live in the taint store: the memory
// folder, the internet and what came from it, or both. It is the per-trace half of
// SessionPostureOf, which is what an answer carries. Rule 8 asks on any live source whatever this
// says and uses it only to word the card. A broken ledger says nothing here, since it names no
// source. A `memory_read` under `sources/` counts as both, because that folder holds synced mail
// and calendar.
func PostureOf(trace string) (memory, internet bool) {
	for _, e := range liveEntries(trace) {
		m, i := readPosture(e.tool, e.what)
		memory, internet = memory || m, internet || i
	}
	return memory, internet
}

// readPosture is what one read of `tool` (naming `what`) adds to a posture.
func readPosture(tool, what string) (memory, internet bool) {
	if !memoryTaintTools[tool] {
		return false, true
	}
	return true, tool == "memory_read" && underSources(what)
}

// underSources reports whether a memory-folder path is the sources/ directory synced mail and
// calendar land in, or a path under it. CLEANED FIRST: `path.Clean` collapses a dot-segment
// detour, so `notes/../sources/mail/1.md` reads as the `sources/mail/1.md` it resolves to on
// disk, and CASE-FOLDED (`EqualFold`, like `str.casefold`): the folder is case-insensitive on macOS.
// A clean that still starts with `..` has escaped the folder, which containment catches long before this.
func underSources(notePath string) bool {
	clean := gopath.Clean(strings.TrimPrefix(strings.TrimSpace(notePath), "./"))
	if clean == "." || clean == ".." || strings.HasPrefix(clean, "../") {
		return false
	}
	head, _, _ := strings.Cut(clean, "/")
	return strings.EqualFold(head, "sources")
}
