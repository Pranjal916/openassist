package policy

import (
	"fmt"
	"path/filepath"
	"slices"

	"openassist/gateway/internal/paths"
	"openassist/gateway/internal/shell"
)

// MANUAL ASKS BEFORE EVERY EDIT AND COMMAND (docs/decisions.md, decision 13, Claude Code's `default`). In a chat whose mint stated Manual, the
// loop's `bash` in the runner asks before any line that does more than read (shell.OnlyInspects): `ls` and `cat README.md` run, `mkdir
// notes` and `npm test` ask. It only adds an ask, after every other rule let the call through, so it is mode-controlled from the safe
// side: Accept edits, Auto and Plan never reach it, and neither does a trace nothing bound (a task's run keeps the asks it had).
//
// EVERY KIND OF WORK ON THE LINE NEEDS ITS OWN GRANT (shell.Kinds). A read runs. An edit is the workspace-write case
// (the class rule 8 offers, so one "Allow workspace edits for this chat" answers both) when every write lands in the workspace and none
// on git's own files, else a command. A delete is answered by the deletes grant the hold already waived, the workspace's code by the
// fetched-code or unread-code waiver that read it; anything else is the command case. A grant covers only its own kind, so `rm -rf
// build && npm test` after "Allow deletes" asks for npm, and `npm test > log.txt` after "Allow workspace edits" asks: npm runs the
// project's code wherever its output goes. The card offers commands first.

// decideManualAsks is Manual's ask, called from ruleManualAsks.
func decideManualAsks(r *request) (Decision, bool) {
	c := r.call
	kase := manualCase(r)
	if kase == "" {
		return Decision{}, false
	}
	r.chatCase = kase
	// "Allow for this task" on this card is for this exact line, and answers as any allow does: `approved-for-this-task` lifts the runner's
	// PATH lock (approved_for_task_shell_test.go), which this rule's grant was never about.
	if alreadyGrantedForRun(r) {
		return Decision{Decision: DecisionAllow, Rule: RuleAllowed, Mutating: true,
			Reason: fmt.Sprintf("you allowed this exact %s call for this task earlier in this run", c.Tool)}, true
	}
	if t, ok := r.acceptTap(); ok {
		return Decision{Decision: DecisionAllow, Rule: RuleApproved, Mutating: true,
			Reason: fmt.Sprintf("approval #%s authorises this exact %s call, once", t.id, c.Tool)}, true
	}
	return Decision{Decision: DecisionNeedApproval, Rule: RuleManualAsks,
		Reason: "this chat is in Manual, which asks before every edit and command; read-only commands run"}, true
}

// manualCase is the case Manual's own ask holds the call under, or "" when Manual lets it through: not the loop's shell in the runner of a
// chat stated Manual, a read-only line, or a line every kind of whose work a grant, the mode or an earlier rule's waiver covers.
func manualCase(r *request) string {
	c := r.call
	if !inRunner(c) || r.plugin != nil || !statedManual(c.TraceID) {
		return ""
	}
	line, ok := commandLine(r.effects)
	if ok && shell.OnlyInspects(line) {
		return ""
	}
	return manualAsks(r, line, ok)
}

// manualAsks is the case Manual's card offers for the line, or "" when a grant, the mode or an earlier rule's waiver covers every kind
// of work on it.
func manualAsks(r *request, line string, ok bool) string {
	kinds, read := shell.Kinds(line, r.policy.IrreversibleBash)
	if !ok || !read {
		kinds = []string{shell.KindCommands}
	}
	writes, inside := workspaceWriteOnly(r)
	_, placed := placedWritesInWorkspace(r)
	placed = placed && !slices.ContainsFunc(shell.WriteSpellings(line), func(spelled string) bool {
		return gitControl(filepath.Join(paths.AbsClean(paths.WorkspaceDir()), spelled))
	})
	var asks []string
	for _, kind := range kinds {
		kase, contained := CaseCommand, []string(nil)
		switch {
		case kind == shell.KindReads:
			continue
		case kind == shell.KindEdits && inside:
			kase, contained = CaseWorkspaceWrite, writes
		case kind == shell.KindEdits && slices.Contains(r.waivedCases, CaseComputedTarget) && placed:
			continue // the "unread commands" grant answered the write nobody could place, and every other write is a workspace edit
		case kind == shell.KindDeletes:
			kase = CaseWorkspaceDestroy
		case kind == shell.KindCode && (slices.Contains(r.waivedCases, CaseFetchedCode) || slices.Contains(r.waivedCases, CaseUnreadCode)):
			continue // the rule that waived it read the line's code itself
		}
		if slices.Contains(r.waivedCases, kase) || modeWaives(r, kase, contained) {
			continue
		}
		asks = append(asks, kase)
	}
	switch {
	case len(asks) == 0:
		return ""
	case slices.Contains(asks, CaseCommand):
		return CaseCommand
	}
	return asks[0]
}
