// Package paths answers where a tool call is allowed to read and write.
//
// Two jobs, both lexical: pull a candidate path out of a tool call's input, and decide
// whether a candidate resolves inside a permitted root. Containment is checked on path
// SEGMENTS, never on string prefix — a root of ".../health" must not admit
// ".../health-secrets/x" just because the strings share one.
//
// It deliberately knows nothing about namespaces as a policy concept: NamespaceRoots takes
// the configured root and the extra roots, not the namespace they came from. That is what
// keeps this package a leaf.
package paths

import (
	"os"
	"path/filepath"
	"strings"
)

// MachineWriteDenies are the directories outside the owner's home that nothing this gateway
// permits may write, and the reason each one is named rather than covered by a principle.
//
// ON A BARE HOST THIS LIST IS THE ENFORCEMENT, not a supplement to one — there is no OS
// sandbox, so a shell that names a path this gateway allows reads and writes exactly what a
// logged-in user could. These three are different: they are the paths code is EXECUTED
// from. A file written into the first entry of the owner's PATH runs as them on their next
// command, which is worse than any note it could have read.
//
// The list stays short deliberately. Enumerating every writable directory on macOS is a
// list nobody can keep true, and the honest posture — everything readable, the home tree and
// the launch paths not writable — is one a reader can check in a minute.
//
// IT LIVES IN THIS LEAF BECAUSE TWO LAYERS NEED IT AND NEITHER MAY IMPORT THE OTHER.
// `internal/policy/effectpaths.go`'s `forbiddenWriteRoots` folds it into containment; the
// rule that holds an outside-the-roots write for a tap refuses to hold for these, because a
// tap cannot be an informed one for a file that runs as the owner on their next command. Two
// copies of this list is one copy going stale.
var MachineWriteDenies = []string{
	"/opt/homebrew",         // Homebrew's prefix on Apple silicon; first on PATH on such machines.
	"/usr/local",            // Homebrew's prefix on Intel, and the same PATH position.
	"/Library/LaunchAgents", // A plist here runs at the next login, boxed by nothing.
}

// Extract pulls a candidate filesystem path out of a tool call's input, reading the keys
// "path", "file_path", "filePath", "target" and "to_path".
//
// It is kept for the AUDIT LINE, which records the path a decision was about. The rules
// themselves read a call's declared effect instead, so a tool naming its destination
// something else is read correctly rather than not at all.
//
// A shell command is never parsed here for a path. Quoting, expansion, globs and redirection
// all defeat a naive scan; what a command line writes is answered by the shell classifier,
// which reports when it could not tell.
func Extract(toolInput map[string]any) (path string, found bool) {
	all := ExtractAll(toolInput)
	if len(all) == 0 {
		return "", false
	}
	return all[0], true
}

// ExtractAll returns every path-shaped argument, in key order. It exists because move_note
// carries TWO paths — the note and its destination (`to_path`) — and a rule that checked
// only the first would containment-check the source and wave the destination through,
// which is exactly the half-open gate the two-enforcement-points design forbids. Callers
// that want one path for a LABEL keep Extract; every rule that DECIDES iterates this.
func ExtractAll(toolInput map[string]any) []string {
	var out []string
	for _, key := range []string{"path", "file_path", "filePath", "target", "to_path"} {
		v, ok := toolInput[key]
		if !ok {
			continue
		}
		s, ok := v.(string)
		if !ok || s == "" {
			continue
		}
		out = append(out, s)
	}
	return out
}

// MemoryDir is OPENASSIST_MEMORY_DIR, or "" when it is not set. When it is, memory is ONE
// folder: it is the note root for every namespace name, which is how the memory layer
// (core/memory/adapters/store.py) resolves it too.
func MemoryDir() string {
	return os.Getenv("OPENASSIST_MEMORY_DIR")
}

// BrainsDir is the tree the owner's notes live in: OPENASSIST_MEMORY_DIR when set, else
// OPENASSIST_BRAINS_DIR, else <OPENASSIST_DATA_DIR|./data>/brains. Kept in lockstep with the
// memory layer's own resolver: the same directory on disk, checked by two independent
// enforcement points.
func BrainsDir() string {
	if v := MemoryDir(); v != "" {
		return v
	}
	if v := os.Getenv("OPENASSIST_BRAINS_DIR"); v != "" {
		return v
	}
	return filepath.Join(DataDir(), "brains")
}

// DataDir is OPENASSIST_DATA_DIR if set, else "./data" — the one directory the program may
// write outside its own checkout.
func DataDir() string {
	if v := os.Getenv("OPENASSIST_DATA_DIR"); v != "" {
		return v
	}
	return "./data"
}

// WorkspaceDir is the run's own folder, where a shell command runs: OPENASSIST_WORKSPACE, which the
// runner reads under the same name, else /workspace (core/runner/protocol.py). It is a tmpfs the
// runner owns, holds none of the owner's files, and is as much the run's own scratch as the data
// directory's `scratch`. A value that is not an absolute path other than the filesystem root
// (empty, `.`, `workspace`, `/`, `/workspace/..`) is no folder to count as scratch: a root of `/`
// would admit every write, so it is read as unset.
func WorkspaceDir() string {
	const fallback = "/workspace"
	v := os.Getenv("OPENASSIST_WORKSPACE")
	if v == "" || !filepath.IsAbs(v) || filepath.Clean(v) == string(filepath.Separator) {
		return fallback
	}
	return v
}

// AbsClean makes p absolute (resolving a relative path against the process's
// current working directory) and lexically cleans it. It never touches the
// filesystem: no symlink resolution, no existence check, no stat.
func AbsClean(p string) string {
	p = filepath.Clean(p)
	if a, err := filepath.Abs(p); err == nil {
		return a
	}
	return p
}

// NamespaceRoots returns the brain root for a namespace (its configured root, or the
// derived default "<brains dir>/<ns>") plus the full list of roots a path may
// permissibly resolve under: the brain root itself, any configured extra roots, and the
// run's own scratch (permitted for every namespace, since agent runs need somewhere to put
// transient output): the data directory's `scratch` and the workspace a shell runs in
// (WorkspaceDir). All returned paths are absolute and clean.
//
// IT TAKES THE TWO FIELDS, NOT THE NAMESPACE. Containment is a question about strings —
// which roots, which candidate — and taking a policy.NamespacePolicy made this file depend on
// the policy types purely to read two of their members. That is the edge that would make
// path containment and policy evaluation a cycle the moment either became its own
// package, and it bought nothing: no caller has a policy.NamespacePolicy that it cannot unpack.
func NamespaceRoots(nsName, configuredRoot string, extraRoots []string) (brainRoot string, roots []string) {
	root := configuredRoot
	if root == "" && MemoryDir() != "" {
		root = MemoryDir()
	}
	if root == "" {
		root = filepath.Join(BrainsDir(), nsName)
	}
	brainRoot = AbsClean(root)

	roots = make([]string, 0, len(extraRoots)+3)
	roots = append(roots, brainRoot)
	for _, r := range extraRoots {
		roots = append(roots, AbsClean(r))
	}
	roots = append(roots, AbsClean(filepath.Join(DataDir(), "scratch")), AbsClean(WorkspaceDir()))
	return brainRoot, roots
}

// WithinRoots reports whether candidate is permitted under roots. A relative
// candidate is first resolved against brainRoot — that is how the Python side
// (core/memory/adapters/store.py resolve()) treats a relative note path, so a relative
// candidate here means the same directory it would mean there.
//
// Containment is checked on path *segments* via filepath.Rel, never on string
// prefix: a root of ".../health" must NOT admit ".../health-secrets/x" just
// because the strings share a prefix. filepath.Rel(root, candidate) that comes back
// as ".." or starting with "../" means candidate is outside root; anything else
// (including "." for an exact match) means it is inside or equal to it.
//
// LEXICAL ONLY — this does not resolve symlinks. A write target usually does not exist yet,
// so there is nothing on disk to resolve, and resolving here would turn a pure decision
// function into one with filesystem I/O and its own error cases. Symlink resolution happens
// one layer up, in policy/realpath.go, which is the one place this program touches the disk
// to decide.
func WithinRoots(candidate, brainRoot string, roots []string) bool {
	return within(candidate, brainRoot, roots, false)
}

// TouchesRoots is WithinRoots with case folded away, and it exists because the two
// questions are NOT the same question and must not share an answer.
//
// WithinRoots is read where true means ALLOWED (the containment rule: a path outside
// every granted root is refused). TouchesRoots is read where true means STOPPED — a
// brain write that has to go through safe_write, a self-write to this gateway's own
// policy file. Folding is only safe in the second sense. Fold in the first and a
// genuinely case-sensitive volume gets WIDER: ".../brains/Personal" is a different real
// directory there, and treating it as inside ".../brains/personal" would admit a path
// the run was never granted. Fold in the second and the rule only ever catches more.
//
// So the split is the fix, not the folding. Every caller picks the sense it means.
//
// WHY THIS IS NEEDED AT ALL: macOS ships a case-INSENSITIVE filesystem by default, so
// ".../data/Brains/personal/note.md" and ".../data/brains/personal/note.md" open the same
// file while comparing unequal. shell.go:594 learned this for command words — `/usr/bin/Curl`
// runs curl — and fixed it there. The same shift applied to a path walked straight past the
// safe-write rail: the gateway answered "not a brain write", nothing paused, and the note was
// overwritten with no card and no road back.
//
// RESIDUAL, named because it is cheaper to state than to discover twice: this folds case but
// not Unicode normalisation, and a case-insensitive filesystem is normalisation-insensitive
// too. It is unreachable through a namespace segment — only [a-z0-9_-] is admitted, so every
// root compared here is ASCII — and becomes reachable only if the data directory itself is
// given a non-ASCII name, where an NFD spelling of an NFC root compares unequal. Closing it
// means a normaliser, which means a dependency.
func TouchesRoots(candidate, brainRoot string, roots []string) bool {
	return within(candidate, brainRoot, roots, true)
}

func within(candidate, brainRoot string, roots []string, fold bool) bool {
	if strings.ContainsRune(candidate, 0) {
		return false
	}

	abs := candidate
	if !filepath.IsAbs(abs) {
		abs = filepath.Join(brainRoot, abs)
	}
	abs = AbsClean(abs)
	if fold {
		abs = strings.ToLower(abs)
	}

	for _, root := range roots {
		if fold {
			root = strings.ToLower(root)
		}
		if abs == root {
			return true
		}
		rel, err := filepath.Rel(root, abs)
		if err != nil {
			continue
		}
		if rel == ".." || strings.HasPrefix(rel, ".."+string(filepath.Separator)) {
			continue
		}
		return true
	}
	return false
}
