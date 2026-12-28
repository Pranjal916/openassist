package policy

import (
	"fmt"
	"net/url"
	"strings"

	"openassist/gateway/internal/shell"
)

// RUNNING WHAT `fetch_source` BROUGHT IN asks once per run and source. In a chat that downloaded a repo, a wheel or an npm package (in this run or an
// earlier turn), a line that runs the workspace's code (a test runner, a package script, an interpreter given a file, a program by path, an
// install that builds; shell.RunsWorkspaceCode) is held with a card that names what was fetched. Allow once admits that one line;
// "Allow for this task" writes a run grant for each source the card named (fetchedCodeGrant). A later line that does nothing but run that code (shell.OnlyRunsWorkspaceCode: its
// install, build and test lines, pip's own listing, a `mkdir -p` in the workspace) is admitted on them as `allowed`, even a spelling the hold would stop for being a program
// it cannot read (`python -m pytest`, `.venv/bin/python -m pytest`). Never `. venv/bin/activate`: the line runs under the runner's PATH lock,
// which kills a script that exports PATH. A source is named with its version (fetchedSources), so a source or a version fetched after the
// yes asks once more, as does a source that is not pinned and is fetched again: no grant covers code nobody saw named. Any other line is
// the rest of the hold's.
// A run in a chat that fetched nothing is untouched. It is part of ruleHold, so it pauses only when this machine pauses, and its card is
// `runs-fetched-code-asks`: the code runs in the runner's room, which is not "can't be undone".

// fetchedCodeGrant prefixes the run grants a run-scoped tap on the card writes, one per source it named: code from that source may run in this run.
const fetchedCodeGrant = "code:fetched:"

// fetchedCodeHold decides a shell line that runs fetched code, or passes.
func fetchedCodeHold(r *request) (Decision, bool) {
	c := r.call
	if !shell.IsTool(c.Tool) || !r.policy.PauseIrreversible {
		return Decision{}, false
	}
	line, ok := commandLine(r.effects)
	if !ok {
		return Decision{}, false
	}
	sources := fetchedSources(c.TraceID)
	if len(sources) == 0 {
		return Decision{}, false
	}
	program, runs := shell.RunsWorkspaceCode(line)
	if !runs {
		return Decision{}, false
	}
	// The owner's standing no on what the line does stands ahead of this card, as it does ahead of the hold's own.
	if isIrreversible(c, r.policy, r.effects) {
		if d, refused := refusedFirst(r, holdFamily(c, r.effects), fmt.Sprintf("tool %q is irreversible", c.Tool)); refused {
			return d, true
		}
	}
	if allGranted(r, c.TraceID, sources) {
		// `mkdir -p` beside the code is a plain write, admitted only when every write lands in the workspace, which the runner checks on its own disk.
		writes, inside := placedWritesInWorkspace(r)
		if _, linked := r.linkPlaces(); linked && inside && shell.OnlyRunsWorkspaceCodeMakingFolders(line, r.policy.IrreversibleBash) {
			r.contained = append(r.contained, writes...)
			// NOT `approved-for-this-task`: that id on a shell call says a human tapped this exact command, and the exec ticket lifts the
			// runner's lock on PATH and the other watched names for it (HumanApproved, approved_for_task_shell_test.go). This grant is for
			// a kind of line, so the line runs as any allowed one does, lock on.
			return Decision{
				Decision: DecisionAllow,
				Rule:     RuleAllowed,
				Reason:   "you allowed the code fetched in this run to run, earlier in this run",
				Mutating: true,
			}, true
		}
		return Decision{}, false
	}
	// Auto lets the runner's fetched code run, and so does an "Allow fetched code for this chat" (modes.go): the rest of the hold still reads the line.
	kase := ""
	if inRunner(c) {
		kase = CaseFetchedCode
	}
	if modeWaives(r, kase, nil) {
		return Decision{}, false
	}
	r.chatCase = kase
	if t, ok := r.acceptTap(); ok {
		if c.ApprovalScope != ScopeRun {
			return Decision{
				Decision: DecisionAllow,
				Rule:     RuleApproved,
				Reason:   fmt.Sprintf("approval #%s lets this command run the code this run fetched (%s), once", t.id, strings.Join(sources, ", ")),
				Mutating: true,
			}, true
		}
		for _, source := range sources {
			t.grants = append(t.grants, fetchedCodeGrant+source)
		}
		return Decision{
			Decision: DecisionAllow,
			Rule:     RuleApproved,
			Reason:   fmt.Sprintf("approval #%s lets this run's commands run the code it fetched (%s)", t.id, strings.Join(sources, ", ")),
			Mutating: true,
			Scope:    ScopeRun,
		}, true
	}
	return Decision{
		Decision: DecisionNeedApproval,
		Rule:     RuleFetchedCodeAsks,
		Reason: fmt.Sprintf("%s runs code from what this run fetched (%s), which is a stranger's code. It runs in the shell's room: no "+
			"network, nothing of yours but its workspace. \"Allow for this task\" lets this run's commands run that code without asking again; "+
			"a source fetched later asks once",
			program, strings.Join(sources, ", ")),
	}, true
}

// allGranted reports whether this run holds the owner's yes for every source in `sources`. A source that is not pinned (a branch, HEAD:
// bytes that can change) counts only on a yes given since this run last fetched it.
func allGranted(r *request, trace string, sources []string) bool {
	before := len(r.used)
	fetchedAt := map[string]int64{}
	for _, e := range liveEntries(trace) {
		if name := sourceName(e.what); e.tool == SourceToolName && e.at > fetchedAt[name] {
			fetchedAt[name] = e.at
		}
	}
	for _, source := range sources {
		grantedAt, _ := grantedAtForRun(trace, fetchedCodeGrant+source)
		if !pinned(source) && grantedAt < fetchedAt[source] || !taintNarrowedGrant(r, trace, fetchedCodeGrant+source, trace) {
			r.used = r.used[:before] // a yes for some of them is no yes for the line
			return false
		}
	}
	return true
}

// fetchedSources names what `fetch_source` brought into this run and, before it, into the chat the run is in (the session's posture row,
// taint_session.go), as the owner would say it: `github:owner/repo@ref`, `pypi:name==version`, `npm:name@version`. A wheel and an npm
// tarball are named by their package and version, so a run that fetched pytest and its four dependencies reads as five names.
func fetchedSources(trace string) []string {
	seen := map[string]bool{}
	var out []string
	add := func(name string) {
		if name != "" && !seen[name] {
			seen[name] = true
			out = append(out, name)
		}
	}
	for _, e := range liveEntries(trace) {
		if e.tool == SourceToolName {
			add(sourceName(e.what))
		}
	}
	taintMu.Lock()
	loadTaintLedgerLocked()
	chat := sessionPosture[SessionKey(boundSessionLocked(trace))].sources
	taintMu.Unlock()
	for _, name := range chat {
		add(name)
	}
	return out
}

// sourceName turns a download's URL back into the source the model asked for, with the version it brought, or the URL itself when it is no
// shape this knows. Registry metadata is read, not run, and names nothing ("").
func sourceName(raw string) string {
	u, err := url.Parse(raw)
	if err != nil {
		return raw
	}
	parts := strings.Split(strings.Trim(u.EscapedPath(), "/"), "/")
	switch strings.ToLower(u.Hostname()) {
	case "codeload.github.com": // /<owner>/<repo>/tar.gz/<ref>
		if len(parts) >= 4 {
			return fmt.Sprintf("github:%s/%s@%s", parts[0], parts[1], strings.Join(parts[3:], "/"))
		}
	case "pypi.org": // /pypi/<name>[/<version>]/json
		return ""
	case "files.pythonhosted.org": // /packages/../<name>-<version>-<tags>.whl, its tail perhaps cut by capForLedger; a wheel's name holds no '-'
		if file := strings.SplitN(parts[len(parts)-1], "-", 3); len(parts) > 1 && len(file) == 3 {
			return "pypi:" + file[0] + "==" + file[1]
		} else if len(parts) > 1 && len(file) == 2 {
			return "pypi:" + file[0] // the version was cut: not pinned
		}
	case "registry.npmjs.org": // /<name>/-/<name>-<version>.tgz, the name scoped as @scope%2fname or @scope/name; any other path is metadata
		name, rest := parts[0], parts[1:]
		if strings.HasPrefix(name, "@") && len(rest) > 0 && !strings.Contains(name, "%2") {
			name, rest = name+"/"+rest[0], rest[1:]
		}
		if unescaped, err := url.PathUnescape(name); err == nil {
			name = unescaped
		}
		if strings.HasSuffix(raw, "…") && (len(rest) != 2 || rest[0] != "-") {
			return raw // cut before its file: a tarball, perhaps, and no metadata this can tell
		}
		if len(rest) != 2 || rest[0] != "-" {
			return ""
		}
		// A version counts only from a whole `<base>-<version>.tgz`: capForLedger may have cut the tail, and a cut version is no pin.
		base := name[strings.LastIndex(name, "/")+1:]
		if file, whole := strings.CutSuffix(rest[1], ".tgz"); whole {
			if version, ok := strings.CutPrefix(file, base+"-"); ok && version != "" {
				return "npm:" + name + "@" + version
			}
		}
		return "npm:" + name
	}
	return raw
}

// pinned reports whether a source names bytes that cannot change: a wheel's or a tarball's version (the registries never replace a file),
// or a commit.
func pinned(source string) bool {
	switch {
	case strings.HasPrefix(source, "github:"):
		ref := source[strings.LastIndex(source, "@")+1:]
		return len(ref) == 40 && strings.Trim(strings.ToLower(ref), "0123456789abcdef") == ""
	case strings.HasPrefix(source, "pypi:"):
		return strings.Contains(source, "==")
	case strings.HasPrefix(source, "npm:"):
		return strings.LastIndex(source, "@") > len("npm:")
	}
	return false
}
