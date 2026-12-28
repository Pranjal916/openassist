package policy

import (
	"path/filepath"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/paths"
)

// resolveEffectPath turns a declared path into the absolute one the rules compare against. A
// relative path means two things: `Write(file_path="Life/note.md")` addresses the brain,
// because the memory layer resolves note paths under the namespace root, while
// `echo hi > out.txt` addresses the run's working directory. An un-based relative path is
// returned unchanged and containment resolves it against the brain root, the narrower reading.
//
// It is a method because a brain path may name which brain: `move_note(to_ns:"personal")`
// resolves its destination under that brain's root on the memory layer's side, so the same
// root must be used here. The name is turned into a root by this package's own derivation,
// never taken from the request; containment refuses an unusable or ungranted name.
func (p *Policy) resolveEffectPath(e v1.Effect, brainRoot, cwd string) string {
	if e.Path == "" || filepath.IsAbs(e.Path) {
		return e.Path
	}
	switch e.RelativeTo {
	case v1.BaseCwd:
		if cwd == "" {
			return e.Path
		}
		return filepath.Join(cwd, e.Path)
	case v1.BaseBrain:
		root := brainRoot
		if e.Namespace != "" && safeNsName(e.Namespace) {
			root, _ = rootsFor(p, e.Namespace)
		}
		if root == "" {
			return e.Path
		}
		return filepath.Join(root, e.Path)
	}
	return e.Path
}

// forbiddenWriteRoots are the trees a write is refused in rather than held for a tap, because
// a tap could not be an informed one there: the machine's launch and execution paths (a
// written file runs unboxed as the owner), this gateway's policy files and credentials (their
// own rules answer earlier; listed so the hold is not reachable by a path those rules spell
// differently), the brains tree (a wholesale overwrite of a note with no road back, which
// rail 4 keeps behind the write primitive's diff) and the data root (the machine's database,
// vault and ledgers; the run's scratch lives inside it and is a granted root, so it never
// reaches here).
func (p *Policy) forbiddenWriteRoots() []string {
	out := make([]string, 0, len(paths.MachineWriteDenies)+len(p.Sources)+len(p.Secrets)+2)
	out = append(out, paths.MachineWriteDenies...)
	out = append(out, p.Sources...)
	out = append(out, p.Secrets...)
	if root := paths.BrainsDir(); root != "" {
		out = append(out, root)
	}
	if root := paths.DataDir(); root != "" {
		out = append(out, root)
	}
	return out
}

// grantedNamespace reports whether an effect names a brain this run may address at all. A name
// that is neither the run's own nor granted is refused whatever the path under it resolves to,
// and so is an unusable name: `to_ns:"../config"` would otherwise derive a root outside the
// brains directory.
func grantedNamespace(c ToolCall, name string) bool {
	if name == "" || name == c.Ns {
		return true
	}
	if !safeNsName(name) {
		return false
	}
	for _, granted := range c.Brains {
		if granted == name {
			return true
		}
	}
	return false
}

// fsEffects filters to the effects that touch a path AND name one. `write_note` declares a
// brain write with no path, which is a fact about the tool rather than a gap: containment
// has nothing to check, and the safe-write rail still knows the write is happening.
func fsEffects(fx []v1.Effect) []v1.Effect {
	var out []v1.Effect
	for _, e := range fx {
		if (e.Kind == v1.KindFsRead || e.Kind == v1.KindFsWrite) && e.Path != "" {
			out = append(out, e)
		}
	}
	return out
}

func writeEffects(fx []v1.Effect) []v1.Effect {
	var out []v1.Effect
	for _, e := range fx {
		if e.Kind == v1.KindFsWrite {
			out = append(out, e)
		}
	}
	return out
}

func netEffects(fx []v1.Effect) []v1.Effect {
	var out []v1.Effect
	for _, e := range fx {
		if e.Kind == v1.KindNet {
			out = append(out, e)
		}
	}
	return out
}

// commandLine is the shell command this call would run, read off the effect the derivation
// already produced. Reading `tool_input["command"]` directly is the argument-name scan this
// design replaced, and is blind to a shell tool whose schema spells it otherwise.
func commandLine(fx []v1.Effect) (string, bool) {
	for _, e := range fx {
		if e.Kind == v1.KindExec && len(e.Argv) > 0 && e.Argv[0] != "" {
			return e.Argv[0], true
		}
	}
	return "", false
}

// CommandLine is the shell command a set of effects would run, for a caller outside this
// package that has to dispatch it. It is exported because the dispatcher was reading
// `tool_input["command"]` itself: it ran `/bin/bash -c ""` for `system_state` and a real shell
// for a connector tool declared inert whose manifest lists a `command` argument.
func CommandLine(fx []v1.Effect) (string, bool) { return commandLine(fx) }

// ExecEffects filters to the effects that RUN something.
func ExecEffects(fx []v1.Effect) []v1.Effect {
	var out []v1.Effect
	for _, e := range fx {
		if e.Kind == v1.KindExec {
			out = append(out, e)
		}
	}
	return out
}

// NetEffects filters to the effects that reach a host, for the arm that performs one.
func NetEffects(fx []v1.Effect) []v1.Effect { return netEffects(fx) }

// unresolved returns the first effect the gateway could not read, or false. It is asked last
// among the effect rules: a destination off the allowlist should be refused for that, and what
// is left over is a question.
func unresolved(fx []v1.Effect) (v1.Effect, bool) {
	for _, e := range fx {
		if e.IsUnknown() {
			return e, true
		}
	}
	return v1.Effect{}, false
}
