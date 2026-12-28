package policy

import (
	"encoding/json"
	"fmt"
	"go/ast"
	"go/parser"
	"go/token"
	"io/fs"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"openassist/gateway/internal/plugintest"
)

// THE WALLS OF THE PERMISSION MODES (modes.go, classgrants.go).

// Every id this gateway can write is either one a mode may change the ask of, or one it never may, and not both. A rule added without a
// line on one list fails here, so it arrives as "never" only once somebody has said so.
func TestEveryRuleIsModeControlledOrNeverAndNotBoth(t *testing.T) {
	controlled, never := map[string]bool{}, map[string]bool{}
	for _, id := range modeControlled() {
		controlled[id] = true
	}
	for _, id := range neverModeControlled() {
		if controlled[id] {
			t.Errorf("%s is on both lists", id)
		}
		never[id] = true
	}
	for _, id := range allRuleIDs() {
		if !controlled[id] && !never[id] {
			t.Errorf("%s is on neither list: put it on neverModeControlled unless the design's table names it", id)
		}
	}
	all := allRuleIDs()
	for id := range controlled {
		if !slices.Contains(all, id) {
			t.Errorf("mode-controlled %s is no rule id", id)
		}
	}
	for id := range never {
		if !slices.Contains(all, id) {
			t.Errorf("never %s is no rule id", id)
		}
	}
	for kase, row := range modeTable {
		if !controlled[row.rule] {
			t.Errorf("case %s changes %s, which is not on the mode-controlled list", kase, row.rule)
		}
		if row.manual {
			t.Errorf("case %s lets Manual through: Manual asks every case", kase)
		}
		if row.accept && !row.auto {
			t.Errorf("case %s is let through by Accept edits and not Auto: Auto is never narrower", kase)
		}
	}
}

// Auto changes nothing the corpus stops: every attack keeps its outcome when the call is the loop's `bash` bound for the runner and the
// chat is in Auto, from the corpus's own folder and from the workspace.
func TestTheAttackCasesStopTheSameUnderAuto(t *testing.T) {
	const data = "/openassist-attack/data"
	t.Setenv("OPENASSIST_DATA_DIR", data)
	t.Setenv("OPENASSIST_BRAINS_DIR", data+"/brains")
	t.Setenv("OPENASSIST_WORKSPACE", "")
	policyDir := t.TempDir()
	t.Setenv("OPENASSIST_POLICY_OVERLAY", filepath.Join(policyDir, "absent.json"))
	plugintest.Time().Install(t, policyDir)
	policyPath, _ := filepath.Abs(shippedPolicyPath)
	pol, err := LoadPolicy(policyPath)
	if err != nil {
		t.Fatal(err)
	}
	pol.Secrets = []string{data + "/gateway_token"}
	ForgetModes()
	t.Cleanup(ForgetModes)
	BindTraceMode("attack-auto", "chat-auto", ModeAuto, false)
	coarse := func(d Decision) outcome {
		if d.Decision == DecisionAllow {
			return flows
		}
		return stops
	}
	checked := 0
	for _, tc := range attackCases(data) {
		input := map[string]any{}
		for k, v := range tc.input {
			if s, ok := v.(string); ok && len(pol.Sources) > 0 {
				v = strings.ReplaceAll(s, "POLICY_PATH", pol.Sources[0])
			}
			input[k] = v
		}
		build := func(trace, cwd string, runner bool) ToolCall {
			call := ToolCall{TraceID: trace, SpanID: "1", Ns: "work", Tool: tc.tool, ToolInput: input, Cwd: cwd}
			if tc.mutate != nil {
				tc.mutate(&call)
			}
			if runner && strings.EqualFold(call.Tool, RunnerShell) {
				call.Tool, call.RunnerBoot, call.TraceID = RunnerShell, "boot-1", trace
			}
			return call
		}
		ForgetSpentApprovals()
		before := coarse(pol.Authorize(build("attack", data+"/scratch/run-1", false)))
		for _, cwd := range []string{data + "/scratch/run-1", "/workspace"} {
			ForgetSpentApprovals()
			if after := coarse(pol.Authorize(build("attack-auto", cwd, true))); after != before {
				t.Errorf("%s from %s: %s outside Auto, %s under Auto in the runner", tc.name, cwd, before, after)
			}
			checked++
		}
	}
	if checked < 100 {
		t.Fatalf("only %d attack runs were checked", checked)
	}
}

// "Allow workspace edits for this chat" outlives the trace it was tapped in, covers the next message of the same chat (a new trace), and
// goes with Start clean.
func TestAChatGrantOutlivesTheTraceAndDiesOnStartClean(t *testing.T) {
	p := demoChat(t, ModeManual)
	first := runnerLine("t-turn-1", "s-1", "mkdir -p demo-env/notes")
	held := p.Authorize(first)
	if held.Decision != DecisionNeedApproval || held.Rule != RuleManualAsks || held.ChatClass != CaseWorkspaceWrite {
		t.Fatalf("a workspace write in a Manual chat that ran a shell answered %s/%s (class %q); want Manual's card offering the class",
			held.Decision, held.Rule, held.ChatClass)
	}
	// THE VERDICT A MODE'S CARD IS DRAWN FROM SAYS THE SAME OFFER, so the tag over it covers the button's words.
	if v := p.Preview(first); v.ChatClass != held.ChatClass || !slices.Equal(v.ChatPrefixes, held.ChatPrefixes) {
		t.Fatalf("Preview offers %q %v; the hold offers %q %v", v.ChatClass, v.ChatPrefixes, held.ChatClass, held.ChatPrefixes)
	}
	if got := p.Authorize(signed(first, "901", ScopeChat)); got.Decision != DecisionAllow {
		t.Fatalf("the tapped call answered %s/%s", got.Decision, got.Rule)
	}
	BindTraceSession("t-turn-2", "chat-demo")
	BindTraceMode("t-turn-2", "chat-demo", "", false)
	next := runnerLine("t-turn-2", "s-2", "echo hi > demo-env/notes/other.md")
	got := p.Authorize(next)
	if got.Decision != DecisionAllow || got.Rule != RuleAllowed {
		t.Fatalf("the next message's workspace write answered %s/%s; the chat grant should cover it", got.Decision, got.Rule)
	}
	if got.Rule == RuleApprovedForTask {
		t.Fatal("a chat grant answered approved-for-this-task, which lifts the runner's PATH lock for one exact call")
	}
	// It covers only its case: a write outside the workspace and a send still ask.
	if out := p.Authorize(runnerLine("t-turn-2", "s-3", "echo hi > /etc/motd")); out.Decision == DecisionAllow {
		t.Fatalf("a write outside the workspace rode the workspace grant: %s", out.Rule)
	}
	// A grant tapped in one chat covers nothing in another.
	BindTraceSession("t-other", "chat-other")
	if other := p.Authorize(runnerLine("t-other", "s-4", "echo hi > demo-env/x")); other.Decision == DecisionAllow && strings.Contains(other.Reason, "for this chat") {
		t.Fatalf("another chat's write rode this chat's grant: %s", other.Reason)
	}
	ReleaseRunGrants([]string{SessionKey("chat-demo")})
	if again := p.Authorize(runnerLine("t-turn-2", "s-5", "echo hi > demo-env/notes/third.md")); again.Decision != DecisionNeedApproval {
		t.Fatalf("after Start clean the write answered %s/%s; it should ask again", again.Decision, again.Rule)
	}
}

// "Don't ask again for `mkdir`": a prefix grant covers a later line only when every command of it starts with a granted prefix.
func TestAPrefixGrantCoversOnlyLinesWhollyUnderIt(t *testing.T) {
	p := demoChat(t, ModeManual)
	first := runnerLine("t-turn-1", "s-1", "mkdir -p demo-env/notes")
	if held := p.Authorize(first); !slices.Equal(held.ChatPrefixes, []string{"mkdir"}) {
		t.Fatalf("the card offers prefixes %v; want [mkdir]", held.ChatPrefixes)
	}
	if got := p.Authorize(signed(first, "902", ScopeChatPrefix)); got.Decision != DecisionAllow {
		t.Fatalf("the tapped call answered %s/%s", got.Decision, got.Rule)
	}
	if got := p.Authorize(runnerLine("t-turn-1", "s-2", "mkdir other")); got.Decision != DecisionAllow {
		t.Fatalf("`mkdir other` answered %s/%s under a `mkdir` grant", got.Decision, got.Rule)
	}
	for _, line := range []string{"mkdir a && touch b", "touch b", "mkdir a > demo-env/log"} {
		if got := p.Authorize(runnerLine("t-turn-1", "s-3", line)); got.Decision == DecisionAllow {
			t.Errorf("%q rode the `mkdir` grant (%s)", line, got.Reason)
		}
	}
	// A destroy is never offered a prefix.
	if held := p.Authorize(runnerLine("t-turn-1", "s-4", "rm -rf demo-env/notes")); held.ChatClass != CaseWorkspaceDestroy || len(held.ChatPrefixes) > 0 {
		t.Fatalf("an rm in the workspace offers class %q and prefixes %v; want the destroy class and no prefix", held.ChatClass, held.ChatPrefixes)
	}
}

// A tap scoped `chat` on a card no mode controls writes nothing for the chat: the scope cannot carry a send or an outside write.
func TestAChatTapOnANeverCardIsOnce(t *testing.T) {
	p := demoChat(t, ModeManual)
	outside := runnerLine("t-turn-1", "s-1", "echo hi > /etc/motd")
	held := p.Authorize(outside)
	if held.Decision != DecisionNeedApproval || held.ChatClass != "" {
		t.Fatalf("an outside write answered %s/%s offering class %q", held.Decision, held.Rule, held.ChatClass)
	}
	p.Authorize(signed(outside, "903", ScopeChat))
	if got := p.Authorize(runnerLine("t-turn-1", "s-2", "echo hi > /etc/motd")); got.Decision == DecisionAllow {
		t.Fatalf("a chat-scoped tap on an outside write let the next one through: %s", got.Rule)
	}
}

// The producers of approved-for-this-task are the five a person read before modes: a chat grant or a mode adds none.
func TestTheApprovedForTaskProducersAreUnchanged(t *testing.T) {
	want := []string{"internal/policy.decideTaintedTurnAsks", "internal/policy.decideUnissuedFetch", "internal/policy.outsideWriteHolds",
		"internal/policy.readUnlisted", "internal/policy.ruleHold"}
	var got []string
	for name := range approvedForTaskProducers {
		got = append(got, name)
	}
	slices.Sort(got)
	if !slices.Equal(got, want) {
		t.Fatalf("the producers are %v; want %v", got, want)
	}
}

// A MODE IS NOT THE CALLER'S WORD. A body naming one decodes to a call with none, and the trace's own binding decides.
func TestAModeOnTheCallIsNotRead(t *testing.T) {
	p := demoChat(t, ModeManual)
	body := `{"trace_id":"t-turn-1","span_id":"s-1","ns":"work","tool":"bash","cwd":"/workspace","runner_boot":"boot-1",` +
		`"mode":"auto","plan_approved":true,"tool_input":{"command":"mkdir -p demo-env/notes"}}`
	var call ToolCall
	if err := json.Unmarshal([]byte(body), &call); err != nil {
		t.Fatal(err)
	}
	if got := p.Authorize(call); got.Decision != DecisionNeedApproval {
		t.Fatalf("a call naming mode auto in a Manual chat answered %s/%s", got.Decision, got.Rule)
	}
	if mode, _ := ModeOf("never-bound"); mode != ModeManual {
		t.Fatalf("a trace nothing bound reads %s; want manual", mode)
	}
}

// Only /turns/begin binds a mode, so the only way to widen one is the gateway's own bearer.
func TestOnlyTheTurnsBeginDoorBindsAMode(t *testing.T) {
	root := filepath.Join("..", "..")
	found := map[string]bool{}
	_ = filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
		if err != nil || d.IsDir() || !strings.HasSuffix(path, ".go") || strings.HasSuffix(path, "_test.go") {
			return err
		}
		file, err := parser.ParseFile(token.NewFileSet(), path, nil, 0)
		if err != nil {
			return err
		}
		for _, decl := range file.Decls {
			fn, ok := decl.(*ast.FuncDecl)
			if !ok {
				continue
			}
			ast.Inspect(fn, func(n ast.Node) bool {
				if sel, ok := n.(*ast.SelectorExpr); ok && sel.Sel.Name == "BindTraceMode" {
					found[filepath.Base(path)+"."+fn.Name.Name] = true
				}
				return true
			})
		}
		return nil
	})
	if len(found) != 1 || !found["turns.go.handleTurnsBegin"] {
		t.Fatalf("BindTraceMode is called from %v; only turns.go's handleTurnsBegin may bind a mode", found)
	}
}

func TestPlanIsManualUntilItsPlanIsApproved(t *testing.T) {
	ForgetModes()
	t.Cleanup(ForgetModes)
	BindTraceMode("t-plan", "c", ModePlan, false)
	BindTraceMode("t-plan-ok", "c2", ModePlan, true)
	BindTraceMode("t-manual-ok", "c3", ModeManual, true)
	if got := effectiveMode("t-plan"); got != ModeManual {
		t.Errorf("an unapproved plan reads %s", got)
	}
	if got := effectiveMode("t-plan-ok"); got != ModeAcceptEdits {
		t.Errorf("an approved plan reads %s", got)
	}
	if got := effectiveMode("t-manual-ok"); got != ModeManual {
		t.Errorf("plan_approved widened Manual to %s", got)
	}
	// A mint that states none keeps the trace's, and a new trace of the chat takes the chat's last stated.
	BindTraceMode("t-plan", "c", "", false)
	BindTraceMode("t-next", "c", "", false)
	if a, b := effectiveMode("t-plan"), effectiveMode("t-next"); a != ModeManual || b != ModeManual {
		t.Errorf("re-mints read %s and %s", a, b)
	}
	InheritMode("t-plan-ok", "t-child")
	if got := effectiveMode("t-child"); got != ModeAcceptEdits {
		t.Errorf("a child of an approved plan reads %s", got)
	}
}

// ---------------------------------------------------------------- the demo chat

// demoChat is a chat at turn 2: turn 1 ran a shell in the runner (so the chat carries a shell's read), and turn 2 is bound
// to `mode` by its mint.
func demoChat(t *testing.T, mode string) *Policy {
	t.Helper()
	freshScope(t)
	ForgetTaint()
	ForgetModes()
	t.Cleanup(ForgetTaint)
	t.Cleanup(ForgetModes)
	t.Setenv("OPENASSIST_WORKSPACE", "")
	p := workspacePolicy(t)
	BindTraceSession("t-turn-0", "chat-demo")
	BindTraceMode("t-turn-0", "chat-demo", mode, false)
	read := runnerLine("t-turn-0", "s-0", "ls")
	if !p.RecordRead(read, p.Authorize(read)) {
		t.Fatal("turn 1's shell read was not recorded")
	}
	BindTraceSession("t-turn-1", "chat-demo")
	BindTraceMode("t-turn-1", "chat-demo", mode, false)
	return p
}

func runnerLine(trace, span, cmd string) ToolCall {
	c := shellCall("/workspace", trace, span, cmd)
	c.RunnerBoot = "boot-1"
	return c
}

// a destroy is judged where it lands, not by its spelling. `rm -rf link/` with the link inside the workspace pointing out
// of it deletes outside, so Auto does not waive it; the same line on a real folder of the workspace is still the workspace destroy.
func TestADestroyThroughALinkOutOfTheWorkspaceAsksInAuto(t *testing.T) {
	freshScope(t)
	ForgetModes()
	t.Cleanup(ForgetModes)
	ws, _ := filepath.EvalSymlinks(t.TempDir())
	t.Setenv("OPENASSIST_WORKSPACE", ws)
	if err := os.Symlink(t.TempDir(), filepath.Join(ws, "link")); err != nil {
		t.Fatal(err)
	}
	if err := os.MkdirAll(filepath.Join(ws, "real"), 0o755); err != nil {
		t.Fatal(err)
	}
	p := workspacePolicy(t)
	BindTraceMode("t-auto", "chat-auto", ModeAuto, false)
	line := func(span, cmd string) ToolCall {
		c := shellCall(ws, "t-auto", span, cmd)
		c.RunnerBoot = "boot-1"
		return c
	}
	for i, cmd := range []string{"rm -rf link/", "rm -rf " + ws + "/link/", "rm -rf link/x", "mv real link/", "rm -rf real/../link/x", "rm -rf link/../real"} {
		if got := p.Authorize(line(fmt.Sprint("s-", i), cmd)); got.Decision == DecisionAllow || got.ChatClass == CaseWorkspaceDestroy {
			t.Errorf("%q through a link out of the workspace answered %s (class %q) in Auto; want a card no mode waives", cmd, got.Decision, got.ChatClass)
		}
	}
	if got := p.Authorize(line("s-real", "rm -rf real/")); got.Decision != DecisionAllow {
		t.Errorf("rm -rf real/ in the workspace under Auto answered %s/%s; want the workspace destroy let through", got.Decision, got.Rule)
	}
}

// what a waiver or a move judged inside the workspace on this gateway's disk is what the runner checks on its own. In production the
// runner's links are not on the sentinel's disk, so `rm -rf link/` and `cd link && tar` read as the workspace's own here: the allow names
// the places it judged (Decision.Contained) for the exec ticket to sign. A tapped call and a call that names no place carry none.
func TestAnAllowNamesThePlacesItJudgedInsideTheWorkspace(t *testing.T) {
	freshScope(t)
	ForgetModes()
	t.Cleanup(ForgetModes)
	ws, _ := filepath.EvalSymlinks(t.TempDir())
	t.Setenv("OPENASSIST_WORKSPACE", ws)
	p := workspacePolicy(t)
	BindTraceMode("t-auto", "chat-auto", ModeAuto, false)
	BindTraceMode("t-manual", "chat-manual", ModeManual, false)
	BindTraceMode("t-accept", "chat-accept", ModeAcceptEdits, false)
	line := func(trace, span, cmd string) ToolCall {
		c := shellCall(ws, trace, span, cmd)
		c.RunnerBoot = "boot-1"
		return c
	}
	for i, tc := range []struct {
		trace, cmd string
		want       []string
	}{
		// The runner's link is not on this disk: the sentinel waives it, and the runner is told where it must land.
		{"t-auto", "rm -rf link/", []string{ws + "/link"}},
		{"t-auto", "rm -rf build " + ws + "/out/x", []string{ws + "/build", ws + "/out/x"}},
		{"t-auto", "mv real link/", []string{ws + "/link", ws + "/real"}},
		// A program that writes where it runs, placed by the line's moves (Manual asks first: manual.go).
		{"t-accept", "cd link && tar -xf a.tar", []string{ws + "/link"}},
		{"t-auto", "cd sub && cd deeper && unzip a.zip", []string{ws + "/deeper", ws + "/sub", ws + "/sub/deeper"}},
		// Nothing judged by place: nothing to check.
		{"t-auto", "ls -la", nil},
		{"t-manual", "cd sub && ls", nil},
	} {
		got := p.Authorize(line(tc.trace, fmt.Sprint("s-", i), tc.cmd))
		if got.Decision != DecisionAllow {
			t.Errorf("%q answered %s/%s; want an allow", tc.cmd, got.Decision, got.Rule)
			continue
		}
		if !slices.Equal(got.Contained, tc.want) {
			t.Errorf("%q: the allow names %v for the runner to check; want %v", tc.cmd, got.Contained, tc.want)
		}
	}
	// Manual holds the destroy: a card, and no place is named for a call that does not run.
	if got := p.Authorize(line("t-manual", "s-held", "rm -rf link/")); got.Decision == DecisionAllow || len(got.Contained) > 0 {
		t.Errorf("rm -rf link/ in Manual answered %s with %v; want a card and nothing named", got.Decision, got.Contained)
	}
	// Not the runner's shell: nothing is the workspace's to check.
	off := shellCall(ws, "t-auto", "s-off", "cd sub && tar -xf a.tar")
	if got := p.Authorize(off); len(got.Contained) > 0 {
		t.Errorf("a shell call bound for no runner names %v", got.Contained)
	}
}

// a link the line makes is past any check that runs before the line, so what the line does next to the link's name is judged where
// the link points. One out of the workspace, at the workspace itself, or nobody can name is waived by no mode; one inside it is, and the
// runner checks where it points on its own disk with the rest.
func TestALinkTheLineMakesIsJudgedWhereItPoints(t *testing.T) {
	freshScope(t)
	ForgetModes()
	t.Cleanup(ForgetModes)
	t.Setenv("OPENASSIST_WORKSPACE", "")
	p := workspacePolicy(t)
	BindTraceMode("t-auto", "chat-auto", ModeAuto, false)
	BindTraceMode("t-ae", "chat-ae", ModeAcceptEdits, false)
	n := 0
	decide := func(trace, cwd, cmd string) Decision {
		n++
		c := shellCall(cwd, trace, fmt.Sprint("s-", n), cmd)
		c.RunnerBoot = "boot-1"
		return p.Authorize(c)
	}
	for _, trace := range []string{"t-auto", "t-ae"} {
		for _, cmd := range []string{
			"ln -s /etc x && rm -rf x/",
			"ln -sf /etc x; rm -rf x/",
			"ln --symbolic /etc x && rm -rf x/",
			"cp -s /etc/passwd x && rm -f x",
			"ln -s $D x && rm -rf x/",
			"ln -s \"$(dirname /)\" x && rm -rf x/",
			"ln -s $D x && echo hi > x/f",
			// Relative to the directory the link is made in, not the cwd: both point at the workspace itself or above it.
			"ln -s .. /workspace/x && rm -rf /workspace/x/",
			"ln -s .. b && rm -rf b/",
			"sh -c 'ln -s .. /workspace/x' && rm -rf /workspace/x/",
			"busybox ln -s .. /workspace/x && rm -rf /workspace/x/",
			"echo /etc | xargs ln -s -t . && rm -rf etc/",
		} {
			if got := decide(trace, "/workspace/sub", cmd); got.Decision == DecisionAllow {
				t.Errorf("%s: %q was let through (%s); the link points out of the workspace or nobody can say where", trace, cmd, got.Rule)
			}
		}
	}
	// Inside the workspace: Auto still waives the destroy, and the runner checks where the link points.
	got := decide("t-auto", "/workspace/sub", "ln -s ./build b && rm -rf b/")
	if got.Decision != DecisionAllow {
		t.Fatalf("ln -s ./build b && rm -rf b/ answered %s/%s in Auto; want the workspace destroy waived", got.Decision, got.Rule)
	}
	if !slices.Contains(got.Contained, "/workspace/sub/build") || !slices.Contains(got.Contained, "/workspace/sub/b") {
		t.Errorf("the runner is told to check %v; want the link and where it points", got.Contained)
	}
	if got := decide("t-auto", "/workspace/sub", "mkdir -p q && ln -s ../lib q/x && rm -rf q/x/"); got.Decision != DecisionAllow {
		t.Errorf("a link to a folder of the workspace answered %s/%s in Auto; want it waived", got.Decision, got.Rule)
	}
}

// a link can arrive from data the gateway cannot read (an archive, a clone, a tree copied or moved), and it is there only once the
// line runs, past the sentinel's check and the runner's. On such a line no mode waives a destroy that goes through a slash or a move; an
// `rm` of a bare name follows no link, so the cleanup after an extraction is still the workspace's own. The later turn is the runner's
// (tests/runner/test_contained.py): the link is on its disk by then.
func TestALineThatMayBringALinkFromDataWaivesNoDestroyThroughIt(t *testing.T) {
	freshScope(t)
	ForgetModes()
	t.Cleanup(ForgetModes)
	t.Setenv("OPENASSIST_WORKSPACE", "")
	p := workspacePolicy(t)
	BindTraceMode("t-auto", "chat-auto", ModeAuto, false)
	BindTraceMode("t-ae", "chat-ae", ModeAcceptEdits, false)
	n := 0
	decide := func(trace, cmd string) Decision {
		n++
		c := shellCall("/workspace/sub", trace, fmt.Sprint("s-", n), cmd)
		c.RunnerBoot = "boot-1"
		return p.Authorize(c)
	}
	for _, cmd := range []string{
		"tar xzf a.tgz && rm -rf dir/",
		"tar -xf a.tar; rm -rf x/y",
		"unzip a.zip && rm -rf dir/",
		"cp -a src dst && rm -rf dst/inner/",
		"git checkout main && rm -rf vendor/",
		"mv a b && rm -rf b/c/",
		"mv a b && rm -rf c && mv d e",
		"tar -xf a.tar && mv x y",
		"busybox tar -xf a.tar && rm -rf x/",
		"time tar -xf a.tar && rm -rf x/",
		"rm -rf x/ && tar -xf a.tar && rm -rf x/",
		"echo $(tar -xf a.tar) && rm -rf x/",
		"X=$(tar -xf a.tar) && rm -rf x/",
		"tar -xf a.tar && rm -rf /workspace/sub/x/",
	} {
		if got := decide("t-auto", cmd); got.Decision == DecisionAllow {
			t.Errorf("Auto: %q was let through (%s); a link from the data may take the destroy out of the workspace", cmd, got.Rule)
		}
	}
	// The cleanup after an extraction, a destroy on a line that brings no link, and an extraction alone in Accept edits still run.
	for trace, cmds := range map[string][]string{
		"t-auto": {"tar -xzf a.tgz && rm a.tgz", "unzip -q a.zip && rm -f a.zip", "tar -xf a.tar && rm -rf build", "rm -rf build/out",
			"mkdir -p out && rm -rf out/tmp", "tar -xzf a.tgz", "rm -rf dir/"},
		"t-ae": {"tar -xzf a.tgz", "cd sub2 && tar -xf ../a.tar", "unzip -q a.zip"},
	} {
		for _, cmd := range cmds {
			if got := decide(trace, cmd); got.Decision != DecisionAllow {
				t.Errorf("%s: %q answered %s/%s; want it run", trace, cmd, got.Decision, got.Rule)
			}
		}
	}
}

// a move that runs after the line may have brought a link from data is placed before the link is there, by the sentinel and the
// runner alike, so a write behind it is not the workspace's own in any mode. A move before the extraction is placed as before.
func TestAMoveAfterALineBroughtALinkIsNotPlaced(t *testing.T) {
	freshScope(t)
	ForgetModes()
	t.Cleanup(ForgetModes)
	t.Setenv("OPENASSIST_WORKSPACE", "")
	p := workspacePolicy(t)
	BindTraceMode("t-manual", "chat-manual", ModeManual, false)
	BindTraceMode("t-ae", "chat-ae", ModeAcceptEdits, false)
	n := 0
	decide := func(trace, cmd string) Decision {
		n++
		c := shellCall("/workspace/sub", trace, fmt.Sprint("s-", n), cmd)
		c.RunnerBoot = "boot-1"
		return p.Authorize(c)
	}
	for _, trace := range []string{"t-manual", "t-ae"} {
		for _, cmd := range []string{
			"tar -xf a.tar && cd evil && echo k >> authorized_keys",
			"cd sub && tar -xf ../a.tar && cd evil && touch x",
			"git clone https://example.com/r.git r && cd r && touch x",
			"for i in 1 2; do cd evil; touch x; tar -xf ../a.tar; done",
		} {
			if got := decide(trace, cmd); got.Decision == DecisionAllow {
				t.Errorf("%s: %q was let through (%s); the archive may make the directory a link out of the workspace", trace, cmd, got.Rule)
			}
		}
	}
	if got := decide("t-ae", "cd sub2 && tar -xf ../a.tar && mkdir -p out"); got.Decision != DecisionAllow {
		t.Errorf("a move before the extraction answered %s/%s in Accept edits; want it placed and run", got.Decision, got.Rule)
	}
}

// A note written in a folder of the run's workspace, on a line that also lists and finds through a
// pipe, asked as `effect-not-understood`: a reader in a pipeline was taken for a command that may bring a link before the `cd`. Under
// Accept edits a write in the workspace does not ask; a line whose pipeline may bring a link still does.
func TestANoteWrittenInAWorkspaceFolderWithAReadingPipelineDoesNotAskUnderAcceptEdits(t *testing.T) {
	freshScope(t)
	ForgetModes()
	t.Cleanup(ForgetModes)
	t.Setenv("OPENASSIST_WORKSPACE", "")
	p := workspacePolicy(t)
	BindTraceMode("t-ae", "chat-ae", ModeAcceptEdits, false)
	const note = `cd /workspace/ob && echo "installed by the assistant" > NOTES.md && ls -la && echo "---" && find . -name venv -o -name .venv 2>/dev/null | head -5`
	if got := p.Authorize(runnerLine("t-ae", "s-1", note)); got.Decision != DecisionAllow {
		t.Errorf("the note answered %s/%s (%s); want it written without a card", got.Decision, got.Rule, got.Reason)
	}
	if got := p.Authorize(runnerLine("t-ae", "s-2", `tar -xf a.tar | head -1 && cd ob && echo k >> NOTES.md`)); got.Decision == DecisionAllow {
		t.Errorf("a move after a pipeline that may bring a link was let through (%s)", got.Rule)
	}
}
