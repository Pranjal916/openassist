package policy

import (
	"fmt"
	"path/filepath"
	"slices"
	"strings"
	"sync"
	"time"

	v1 "openassist/gateway/api/v1"
	"openassist/gateway/internal/paths"
	"openassist/gateway/internal/shell"
)

// PERMISSION MODES: Manual, Accept edits, Plan, Auto (docs/decisions.md, decision 13). A mode changes an ask only where this gateway's own verdict
// says the call is the loop's `bash` in the runner, or a write inside the run's workspace, and only for the cases `modeTable` names.
// Every other rule is never mode-controlled (`neverModeControlled`), so a rule added tomorrow arrives walled: modes_test.go fails until
// it is put on one list.
//
// THE MODE IS NEVER THE CALLER'S WORD. It is bound to a trace at /turns/begin, the trusted door behind this gateway's own bearer, which the
// agent and every room lack (a capability there is a 401); `Request` carries no mode field, so an /authorize body naming one is an unknown
// key nobody reads. The console states it from the owner's own request (the composer's turn body), never from a database row the agent can
// write. A mint that states none keeps the trace's binding, else the chat's last stated one; a trace with neither is Manual.

const (
	ModeManual      = "manual"
	ModeAcceptEdits = "accept_edits"
	ModePlan        = "plan"
	ModeAuto        = "auto"
)

// PermissionModes is every mode a mint may state, in the composer's order.
func PermissionModes() []string { return []string{ModeManual, ModeAcceptEdits, ModePlan, ModeAuto} }

// The five mode-controlled cases. Each names the rule whose ask it changes.
const (
	CaseWorkspaceWrite   = "workspace-write"   // tainted-turn-asks on a write inside the workspace (`mkdir`, a heredoc)
	CaseUnreadCode       = "unread-code"       // irreversible-needs-approval held only for code it cannot read: a workspace program asked what it is
	CaseWorkspaceDestroy = "workspace-destroy" // irreversible-needs-approval on a destroy inside the workspace
	CaseFetchedCode      = "fetched-code"      // runs-fetched-code-asks
	CaseComputedTarget   = "computed-target"   // effect-not-understood on a readable line whose target is computed
	CaseCommand          = "command"           // manual-asks on a line that runs more than a read and writes nowhere but the workspace
)

type modeRow struct {
	rule                 string
	manual, accept, auto bool // true: the mode lets the case through without a card
}

// modeTable is the design's table. Plan holds all five until the plan is accepted, then is Accept edits (effectiveMode).
var modeTable = map[string]modeRow{
	CaseWorkspaceWrite:   {RuleTaintedTurnAsks, false, true, true},
	CaseUnreadCode:       {RuleNeedsApproval, false, true, true},
	CaseWorkspaceDestroy: {RuleNeedsApproval, false, false, true},
	CaseFetchedCode:      {RuleFetchedCodeAsks, false, false, true},
	CaseComputedTarget:   {RuleEffectNotUnderstood, false, false, true},
	CaseCommand:          {RuleManualAsks, false, true, true},
}

// ModeCases is every mode-controlled case, for the wire and the tests.
func ModeCases() []string {
	return []string{CaseWorkspaceWrite, CaseUnreadCode, CaseWorkspaceDestroy, CaseFetchedCode, CaseComputedTarget, CaseCommand}
}

// modeControlled is every rule a mode may change the ask of, read off the table.
func modeControlled() []string {
	return []string{RuleTaintedTurnAsks, RuleNeedsApproval, RuleFetchedCodeAsks, RuleEffectNotUnderstood, RuleManualAsks}
}

// neverModeControlled is every other rule id, listed by hand: a new id on neither list fails modes_test.go.
func neverModeControlled() []string {
	return []string{
		RuleAllowed, RuleNamespaceNameUnsafe, RulePolicyFileNotWritable, RuleNamesOwnCredential,
		RuleToolDenied, RuleToolNotAllowed, RulePluginOff, RulePluginArgumentMissing, RuleCardCannotShow, RuleToolNotDeclared,
		RuleSpentLedgerUnreadable, RuleDestinationUnknown, RuleEgressNotAllowlisted, RuleContentToFetchOnly, RuleEgressUserinfoRefused,
		RulePathOutsideNamespace, RuleOutsideNeedsGrant, RuleShellNetworkHasATool, RuleBrainWriteNotSafe,
		RuleIrreversibleUnpaused, RuleApproved, RuleApprovalUnverified, RuleEgressAsks, RuleApprovedForTask, RuleAskFirst,
		RuleSearchQueryTooLong, RuleParkRefused, RuleParkClosed, RuleSpawnNested, RuleHelperNeverAsks,
		RuleFetchURLNotIssued, RuleRecipientFromOutsideAsks, RuleOutboundStringAsks, RuleOutsideSpanAsks, RulePrivateData,
		RuleBadMethod, RuleUnauthenticated, RuleMalformedRequest, RuleTraceNotYours,
		RuleTraceNeedsCapability, RuleScopeOutside, RuleScopeWiderThanParent, RuleRoomToolUnnamed, RuleServiceNotGranted,
		RuleAuditUnwritable, RuleTaintLedgerUnwritable, RuleBrokerUnavailable, RuleGatewayPanic,
	}
}

// ---------------------------------------------------------------- the binding

type modeBinding struct {
	mode         string
	planApproved bool
	at           time.Time
}

var (
	modeMu       sync.Mutex
	traceModes   = map[string]modeBinding{}
	sessionModes = map[string]modeBinding{}
)

// ValidMode reports whether a mint may state `mode`; "" states none.
func ValidMode(mode string) bool {
	for _, m := range PermissionModes() {
		if mode == m {
			return true
		}
	}
	return mode == ""
}

// BindTraceMode records the mode a mint stated for `trace` and its chat. A mint that states none keeps the trace's binding, else takes the
// chat's last stated one. Only the /turns/begin handler calls it (modes_test.go walks the module for callers).
func BindTraceMode(trace, session, mode string, planApproved bool) {
	if trace == "" {
		return
	}
	modeMu.Lock()
	defer modeMu.Unlock()
	now := runGrantClock()
	cutoff := now.Add(-TaskGrantTTL)
	for t, b := range traceModes {
		if b.at.Before(cutoff) {
			delete(traceModes, t)
		}
	}
	if mode == "" {
		if _, held := traceModes[trace]; held {
			return
		}
		if b, ok := sessionModes[SessionKey(session)]; ok && session != "" {
			traceModes[trace] = modeBinding{b.mode, b.planApproved, now}
		}
		return
	}
	b := modeBinding{mode, mode == ModePlan && planApproved, now}
	traceModes[trace] = b
	if session != "" {
		sessionModes[SessionKey(session)] = b
	}
}

// InheritMode gives a child trace its parent's binding, never a wider one: a child names no mode of its own.
func InheritMode(parent, child string) {
	modeMu.Lock()
	defer modeMu.Unlock()
	if b, ok := traceModes[parent]; ok && child != "" {
		b.at = runGrantClock()
		traceModes[child] = b
	}
}

// statedManual reports whether `trace` is bound to Manual as stated, not read as Manual for want of a binding or for an unapproved plan:
// Manual's own ask (manual.go) is the owner's choice, and a task's run or a channel turn nothing bound keeps the asks it had.
func statedManual(trace string) bool {
	modeMu.Lock()
	defer modeMu.Unlock()
	b, ok := traceModes[trace]
	return ok && b.mode == ModeManual
}

// ModeOf is the mode `trace` was bound to as stated, and whether its plan was approved; Manual for a trace nothing bound.
func ModeOf(trace string) (mode string, planApproved bool) {
	modeMu.Lock()
	defer modeMu.Unlock()
	if b, ok := traceModes[trace]; ok {
		return b.mode, b.planApproved
	}
	return ModeManual, false
}

// effectiveMode is the column of modeTable a trace reads: Plan is Manual until its plan is approved, then Accept edits.
func effectiveMode(trace string) string {
	mode, approved := ModeOf(trace)
	if mode == ModePlan {
		if approved {
			return ModeAcceptEdits
		}
		return ModeManual
	}
	return mode
}

// ForgetModes drops every binding. Only for tests.
func ForgetModes() {
	modeMu.Lock()
	defer modeMu.Unlock()
	traceModes, sessionModes = map[string]modeBinding{}, map[string]modeBinding{}
}

// ---------------------------------------------------------------- the cases

// RunnerShell is the loop's own shell tool, the one the runner runs.
const RunnerShell = "bash"

// inRunner reports whether the call is the loop's `bash` bound for the runner and run in its workspace: an exec ticket for it is minted only
// against the runner's boot id, so the line can run nowhere else, and a line run from any other folder is not the case the modes are about.
func inRunner(c ToolCall) bool {
	if c.Tool != RunnerShell || strings.TrimSpace(c.RunnerBoot) == "" || !filepath.IsAbs(c.Cwd) {
		return false
	}
	cwd := filepath.Clean(c.Cwd)
	return cwd == paths.AbsClean(paths.WorkspaceDir()) || inWorkspace(cwd)
}

// inWorkspace reports whether a resolved path lies inside the runner's workspace (paths.WorkspaceDir), and not the folder itself.
func inWorkspace(candidate string) bool {
	ws := paths.AbsClean(paths.WorkspaceDir())
	return candidate != ws && filepath.IsAbs(candidate) && containedAfterResolve(candidate, ws, []string{ws})
}

// destroyedInWorkspace reports whether a destroy's operand lands inside the workspace once its links are followed, and is not the workspace
// itself: `rm -rf link/` deletes what the link points at.
func destroyedInWorkspace(target string) bool {
	return inWorkspace(target) && resolveForDecision(target) != resolveForDecision(paths.AbsClean(paths.WorkspaceDir()))
}

// workspaceWriteOnly reports whether every write the call makes lands inside the workspace and it sends nothing: rule 8's ask on it is
// the mode-controlled workspace write. A write nobody can place is not one, and neither is one to git's own files (gitControl). The
// writes are what a waiver has the runner check.
func workspaceWriteOnly(r *request) ([]string, bool) {
	if !inRunner(r.call) || slices.ContainsFunc(r.effects, func(e v1.Effect) bool { return e.IsUnknown() || e.Kind == v1.KindNet }) {
		return nil, false
	}
	writes, placed := placedWritesInWorkspace(r)
	return writes, placed && len(writes) > 0
}

// placedWritesInWorkspace reports whether every write the call names a place for lands inside the workspace on no file of git's own, with
// those places; a write nobody can place is left to its own case (CaseComputedTarget), which waives that write and never these.
func placedWritesInWorkspace(r *request) ([]string, bool) {
	var writes []string
	for _, e := range r.effects {
		if e.Kind == v1.KindFsWrite && !e.IsUnknown() {
			target := r.policy.resolveEffectPath(e, r.brainRoot, r.call.Cwd)
			if !inWorkspace(target) || gitControl(target) {
				return nil, false
			}
			writes = append(writes, target)
		}
	}
	return writes, true
}

// gitControl reports whether a write lands on git's own files: `.git` or anything under it (config, hooks, info), or a `.gitattributes`.
// They name programs git runs (`core.fsmonitor`, `diff.external`, a hook, a filter), and a `git status` Manual reads as read-only runs
// them, so an edits grant planting one would let a command through with no card.
//
// A bare repository has no `.git`: any folder holding `HEAD`, `objects/` and `refs/` is one, with its `config` and `hooks/` beside them.
// Which folder git will take for one cannot be told from a single write, so a file named `config` or `HEAD`, or anything under a
// folder (inside the workspace) named `objects`, `refs` or `hooks`, is the commands case too.
func gitControl(target string) bool {
	for _, part := range strings.Split(filepath.ToSlash(target), "/") {
		if strings.EqualFold(part, ".git") {
			return true
		}
	}
	base := filepath.Base(target)
	if strings.EqualFold(base, ".gitattributes") || strings.EqualFold(base, "config") || strings.EqualFold(base, "HEAD") {
		return true
	}
	rel, err := filepath.Rel(paths.AbsClean(paths.WorkspaceDir()), target)
	if err != nil {
		return true
	}
	parts := strings.Split(filepath.ToSlash(rel), "/")
	for _, part := range parts[:len(parts)-1] {
		if strings.EqualFold(part, "objects") || strings.EqualFold(part, "refs") || strings.EqualFold(part, "hooks") {
			return true
		}
	}
	return false
}

// holdCase names the mode-controlled case of ruleHold's ask, or "": the loop's `bash` in the runner on a line that only asks the
// workspace's own programs what they are (unread, shell.OnlyDescribesWorkspacePrograms; one handed work stays never), a destroy whose every target is inside the workspace, or a readable line whose only objection is a
// write target it cannot place. A destroy's case comes with its operands, which a waiver has the runner check.
func holdCase(r *request, holdRule string, irreversible, cannotTell bool) (string, []string) {
	c := r.call
	if !inRunner(c) || r.plugin != nil {
		return "", nil
	}
	line, ok := commandLine(r.effects)
	if !ok {
		return "", nil
	}
	patterns := r.policy.IrreversibleBash
	switch {
	case holdRule == RuleEffectNotUnderstood && !irreversible:
		if _, readable := shell.Commands(line); !readable {
			return "", nil
		}
		for _, e := range r.effects {
			if e.IsUnknown() && e.Kind != v1.KindFsWrite || e.Kind == v1.KindNet {
				return "", nil
			}
		}
		return CaseComputedTarget, nil
	case holdRule == RuleNeedsApproval && irreversible && !cannotTell:
		if !shell.Destroys(line, patterns) && shell.OnlyDescribesWorkspacePrograms(line, patterns) {
			return CaseUnreadCode, nil
		}
		var operands []string
		within := func(target string) bool {
			operands = append(operands, target)
			return destroyedInWorkspace(target)
		}
		if shell.DestroysOnlyUnder(line, c.Cwd, paths.AbsClean(paths.WorkspaceDir()), patterns, within) {
			return CaseWorkspaceDestroy, operands
		}
	}
	return "", nil
}

// mustLandInWorkspace is what an allow of the loop's `bash` in the runner has the runner check on its own disk before it runs (Decision.Contained): the places a waiver judged inside the workspace (modeWaives), and the folders the line's moves placed a program
// that writes where it runs, or a relative destination, in (shell.Classification.Placed), which lets `cd sub && tar -xf a.tar` through in
// every mode and `cd sub && mkdir -p notes` where the mode lets workspace edits through. Both were
// placed by following links on this gateway's disk, and the links that count are in the runner's /workspace. Where the line's own links
// point is checked with them (linkPlaces): `ln -s ./build b && rm -rf b/` lands where build does on the runner's disk.
func (r *request) mustLandInWorkspace() []string {
	if !inRunner(r.call) {
		return nil
	}
	out := slices.Clone(r.contained)
	if line, ok := commandLine(r.effects); ok {
		out = append(out, shell.Classify(line, r.call.Cwd).Placed...)
	}
	// Every link the line makes is checked on the runner's disk, waived or not: a bare `ln -s ./build b` lands where build does
	// there.
	places, _ := r.linkPlaces()
	out = append(out, slices.DeleteFunc(places, func(p string) bool { return !inWorkspace(p) })...)
	slices.Sort(out)
	return slices.Compact(out)
}

// linkPlaces are where the links the runner's line makes may point or be made (shell.LinkPlaces), and whether every one is placed inside
// the workspace. What the line does next to a link's name it does where the link points, which no check before the line runs can see:
// `ln -s /etc x && rm -rf x/`, `ln -s .. b && rm -rf b/`. A line whose links leave the workspace, point at the workspace
// itself or cannot be placed is not waived by any mode (modeWaives).
func (r *request) linkPlaces() ([]string, bool) {
	line, ok := commandLine(r.effects)
	if !inRunner(r.call) || !ok {
		return nil, true
	}
	places, placed := shell.LinkPlaces(line, r.call.Cwd)
	return places, placed && !slices.ContainsFunc(places, func(p string) bool { return !inWorkspace(p) })
}

// modeWaives reports whether this mode-controlled ask is let through without a card: the chat's mode allows the case, or an "Allow for
// this chat" grant covers it (classgrants.go). It records the case on the request, so the allow at the end of the chain says why and
// is tagged as a change, and the places the case judged inside the workspace (`contained`), which the exec ticket has the runner
// check on its own disk: this gateway followed the links on its own. A line that makes a link out of the workspace is never
// waived (linkPlaces).
func modeWaives(r *request, kase string, contained []string) bool {
	if kase == "" {
		return false
	}
	if _, inside := r.linkPlaces(); !inside {
		return false
	}
	// A WRITE AFTER A COMMAND THAT MAY BRING A LINK FROM DATA is not waived: `tar -xf a.tar && echo hi > x/file` with `x -> /etc` in the
	// archive lands where no pre-run check can see. The destroy case has its own guard (shell.DestroysOnlyUnder).
	if kase != CaseWorkspaceDestroy {
		if line, ok := commandLine(r.effects); ok && shell.BringsLinks(line) {
			return false
		}
	}
	row, known := modeTable[kase]
	if !known {
		return false
	}
	allowed := false
	switch effectiveMode(r.call.TraceID) {
	case ModeManual:
		allowed = row.manual
	case ModeAcceptEdits:
		allowed = row.accept
	case ModeAuto:
		allowed = row.auto
	}
	if allowed {
		mode, _ := ModeOf(r.call.TraceID)
		r.waived = append(r.waived, fmt.Sprintf("this chat's mode (%s) lets %s through", modeWords[mode], caseWords[kase]))
		r.contained = append(r.contained, contained...)
		r.waivedCases = append(r.waivedCases, kase)
		return true
	}
	if g, ok := chatGrantCovers(r, kase); ok {
		r.waived = append(r.waived, fmt.Sprintf("you allowed %s for this chat", g))
		r.contained = append(r.contained, contained...)
		r.waivedCases = append(r.waivedCases, kase)
		return true
	}
	return false
}

var modeWords = map[string]string{ModeManual: "Manual", ModeAcceptEdits: "Accept edits", ModePlan: "Plan", ModeAuto: "Auto"}

// caseWords is what each case is called on a card's "Allow … for this chat" and in a waived allow's reason.
var caseWords = map[string]string{
	CaseWorkspaceWrite:   "workspace edits",
	CaseUnreadCode:       "the workspace's own programs",
	CaseWorkspaceDestroy: "deletes inside the workspace",
	CaseFetchedCode:      "fetched code",
	CaseComputedTarget:   "unread commands",
	CaseCommand:          "commands",
	CaseSearches:         "web searches",
	CaseTaskBriefs:       "background tasks",
}

// CaseWords is caseWords, for the server's card.
func CaseWords(kase string) string { return caseWords[kase] }
