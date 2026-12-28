package policy

import (
	"go/ast"
	"go/parser"
	"go/token"
	"io/fs"
	"os"
	"path/filepath"
	"sort"
	"strconv"
	"strings"
	"testing"
	"time"
)

// ONLY A GRANT ON A SHELL CALL'S OWN FINGERPRINT CAN MARK ITS TICKET APPROVED.
//
// `HumanApproved` trusts the rule name: `approved-by-owner` or `approved-for-this-task` on a shell call lifts the runner's read-only lock on PATH and the other watched
// names for that one command. That is only safe while every grant behind the second name is for THIS EXACT call. One answer is not: `readUnlisted` admits a HOST for the
// run, and it never reaches a shell call only because it answers a `web_fetch` alone. So the wall has two halves, and each fails when a future change widens a grant.
//
//	the sites     every place in the module that names the rule is on a list a person read, so a producer or a reader cannot be added without the question being asked
//	the behaviour a shell call is admitted for the task only by a grant for its own fingerprint, whichever grants are live beside it

// approvedForTaskProducers is every declaration in the module that answers `approved-for-this-task`, with what its answer rests on. One missing from this list
// answers the rule with a grant nobody checked against a shell call: read it, then add it with the behaviour it is held to below.
var approvedForTaskProducers = map[string]string{
	// An exact call, by the fingerprint of the tool, the place and the arguments (alreadyGrantedForRun).
	"internal/policy.ruleHold":              "exact call; a shell call reaches it (an irreversible command)",
	"internal/policy.outsideWriteHolds":     "exact call; a shell call reaches it (a redirect outside every root)",
	"internal/policy.decideTaintedTurnAsks": "exact call; a shell call reaches it (a write or a send in a tainted turn)",
	"internal/policy.decideUnissuedFetch":   "exact call; a `web_fetch` alone (unissuedFetch)",
	// A host, for the run: the one grant wider than a call.
	"internal/policy.readUnlisted": "a host; a `web_fetch` alone (it is not this rule's question for any other tool)",
}

// approvedForTaskReaders is every other declaration that names the rule or its string: what trusts it, what lists it and what records it. A reader that decided
// something from the name (HumanApproved lifts the runner's lock on it) is the reason this list is read, and a new one is a new thing resting on the rule.
var approvedForTaskReaders = map[string]string{
	"internal/policy.HumanApproved":       "the exec ticket's `Approved`, which lifts the runner's lock for a shell command (internal/server/exec.go)",
	"internal/audit.isApprovedRule":       "the audit row's spend column: a repeat under a run grant is recorded as a spend",
	"internal/audit.Auditor.recordFor":    "the audit row's scope: `run`",
	"internal/policy.chain":               "declares which rules may answer it (`produces`), and answers nothing",
	"internal/policy.allRuleIDs":          "the list of ids a coverage test reads",
	"internal/policy.neverModeControlled": "lists it as a rule no permission mode changes (modes.go), and answers nothing",
}

// The walk is over the WHOLE module, not the policy package, and over every reference, not two shapes of one: the identifier (as `policy.RuleApprovedForTask` or bare,
// passed to a helper, assigned to a variable, put in a positional literal or a package-level var) and the string itself. A producer anywhere, a helper a rule calls
// included (which `chain`'s `produces` lists do not see: `outsideWriteHolds` answers it under `ruleContainment`, which does not name it), is found.
func TestEveryPlaceThatNamesApprovedForTheTaskIsOnAVettedList(t *testing.T) {
	root := filepath.Join("..", "..")
	if _, err := os.Stat(filepath.Join(root, "go.mod")); err != nil {
		t.Fatalf("the walk does not start at the gateway module: %v", err)
	}
	found, files := map[string]bool{}, 0
	err := filepath.WalkDir(root, func(path string, d fs.DirEntry, err error) error {
		if err != nil {
			return err
		}
		if d.IsDir() {
			if d.Name() == "testdata" || d.Name() == "vendor" {
				return fs.SkipDir
			}
			return nil
		}
		if !strings.HasSuffix(path, ".go") || strings.HasSuffix(path, "_test.go") {
			return nil
		}
		file, err := parser.ParseFile(token.NewFileSet(), path, nil, 0)
		if err != nil {
			return err
		}
		files++
		rel, _ := filepath.Rel(root, path)
		pkg := filepath.ToSlash(filepath.Dir(rel))
		for _, unit := range declUnits(file) {
			name := pkg + "." + unit.name
			ast.Inspect(unit.node, func(n ast.Node) bool {
				switch n := n.(type) {
				case *ast.ValueSpec: // the constant's own declaration is the one place that is not a use
					for _, id := range n.Names {
						if id.Name == "RuleApprovedForTask" {
							return false
						}
					}
				case *ast.Ident:
					if n.Name == "RuleApprovedForTask" {
						found[name] = true
					}
				case *ast.BasicLit:
					if value, err := strconv.Unquote(n.Value); n.Kind == token.STRING && err == nil && value == RuleApprovedForTask {
						found[name] = true
					}
				}
				return true
			})
		}
		return nil
	})
	if err != nil {
		t.Fatal(err)
	}
	if files < 50 {
		t.Fatalf("the walk read %d files: it is not reading the module it thinks it is", files)
	}
	var names []string
	for name := range found {
		names = append(names, name)
	}
	sort.Strings(names)
	for _, name := range names {
		_, producer := approvedForTaskProducers[name]
		_, reader := approvedForTaskReaders[name]
		if !producer && !reader {
			t.Errorf("%s names approved-for-this-task and is on neither approvedForTaskProducers nor approvedForTaskReaders: if it answers the rule, decide whether a shell "+
				"call can reach it and that its grant is for the call's own fingerprint, then list it and drive it below; if it reads the rule, say what rests on it", name)
		}
	}
	for _, list := range []map[string]string{approvedForTaskProducers, approvedForTaskReaders} {
		for name := range list {
			if !found[name] {
				t.Errorf("%s is vetted and no longer names approved-for-this-task: take it off", name)
			}
		}
	}
}

// declUnit is a piece of a file a use is placed in: a function (`Type.Method` for a method), or each spec of a var, const or type declaration on its own, so a new entry in
// a grouped `var ( … )` block is named by itself and cannot hide under a name somebody vetted.
type declUnit struct {
	name string
	node ast.Node
}

func declUnits(file *ast.File) []declUnit {
	var out []declUnit
	for _, decl := range file.Decls {
		switch d := decl.(type) {
		case *ast.FuncDecl:
			name := d.Name.Name
			if d.Recv != nil && len(d.Recv.List) > 0 {
				recv := d.Recv.List[0].Type
				if star, ok := recv.(*ast.StarExpr); ok {
					recv = star.X
				}
				if id, ok := recv.(*ast.Ident); ok {
					name = id.Name + "." + name
				}
			}
			out = append(out, declUnit{name, d})
		case *ast.GenDecl:
			for _, spec := range d.Specs {
				switch spec := spec.(type) {
				case *ast.ValueSpec:
					var names []string
					for _, id := range spec.Names {
						names = append(names, id.Name)
					}
					out = append(out, declUnit{strings.Join(names, ","), spec})
				case *ast.TypeSpec:
					out = append(out, declUnit{spec.Name.Name, spec})
				}
			}
		}
	}
	return out
}

// shellScenario is one way a shell call reaches `approved-for-this-task`: a policy, the call, whether the trace has read outside content first, and what it
// must NOT admit: the same shape for another file, in another run, from another place, under another spelling of the tool.
type shellScenario struct {
	name    string
	policy  *Policy
	tainted bool
	call    ToolCall
	other   string // another command of the same shape
	cwd     string // another place to run the same command
}

func shellScenarios(t *testing.T, dir string) []shellScenario {
	t.Helper()
	brains := t.TempDir()
	outside := filepath.Join(t.TempDir(), "note.md")

	hold := fetchPolicy() // `rm` is irreversible: ruleHold
	outsideWrite := taintPolicy()
	outsideWrite.PauseIrreversible = true // a file created outside every root is a card only where there is somebody to ask
	outsideWrite.Namespaces = map[string]NamespacePolicy{"work": {BrainRoot: brains}}
	taintedWrite := taintPolicy() // a scratch write is plain until the turn has read something outside

	bash := func(cwd, command string) ToolCall {
		return ToolCall{TraceID: "t-1", SpanID: "s-1", Ns: "work", Tool: "Bash", Cwd: cwd, ToolInput: map[string]any{"command": command}}
	}
	scratch := func(file string) string { return filepath.Join(dir, "scratch", file) }
	return []shellScenario{
		{"an irreversible command (ruleHold)", hold, false, bash(dir, "rm -rf /workspace/*"), "rm -rf /workspace/other", t.TempDir()},
		{"a file written outside every root (outsideWriteHolds)", outsideWrite, false, bash(brains, "echo hi > "+outside), "echo hi > " + outside + "2", t.TempDir()},
		{"a write in a turn that read outside content (decideTaintedTurnAsks)", taintedWrite, true, bash(dir, "echo hi > "+scratch("x.txt")), "echo hi > " + scratch("y.txt"), t.TempDir()},
	}
}

func TestAShellCallIsApprovedForTheTaskOnlyByAGrantOnItsOwnFingerprint(t *testing.T) {
	dir := freshTaintScope(t)
	for _, sc := range shellScenarios(t, dir) {
		t.Run(sc.name, func(t *testing.T) {
			ForgetRunGrants() // each scenario starts with no grant, no taint and the tap's id unspent
			ForgetTaint()
			ForgetSpentApprovals()
			p, call := sc.policy, sc.call
			if sc.tainted {
				taintByShell(t, p, call.TraceID)
				// A grant covers a call that writes only if it was given after the turn's first read (taintNarrowedGrant).
				defer ParkRunGrantClockForTest(func() time.Time { return time.Now().Add(time.Minute) })()
			}
			if d := p.Authorize(call); d.Decision != DecisionNeedApproval || HumanApproved(d) {
				t.Fatalf("before any tap the call answered %s/%s", d.Decision, d.Rule)
			}
			tapped := p.Authorize(signed(call, "9", ScopeRun))
			if tapped.Decision != DecisionAllow || tapped.Rule != RuleApproved || !HumanApproved(tapped) {
				t.Fatalf("the tapped call answered %s/%s", tapped.Decision, tapped.Rule)
			}

			// The tap minted one grant, and it is the call's own fingerprint: never a host, a mark or a tool.
			runGrantsMu.Lock()
			var what []string
			for key := range runGrants {
				what = append(what, strings.SplitN(key, runKeySep, 2)[1])
			}
			runGrantsMu.Unlock()
			if len(what) != 1 || !strings.HasPrefix(what[0], "sha:") {
				t.Fatalf("a run-scoped tap on a shell call minted %q, want one grant on a fingerprint", what)
			}

			repeat := call
			repeat.SpanID = "s-2"
			if d := p.Authorize(repeat); d.Decision != DecisionAllow || d.Rule != RuleApprovedForTask || !HumanApproved(d) {
				t.Errorf("the same call again in the same run answered %s/%s", d.Decision, d.Rule)
			}

			variants := map[string]ToolCall{}
			set := func(name string, change func(c *ToolCall)) {
				c := call
				c.SpanID = "s-" + name
				c.ToolInput = map[string]any{"command": call.ToolInput["command"]}
				change(&c)
				variants[name] = c
			}
			set("another command of the same shape", func(c *ToolCall) { c.ToolInput["command"] = sc.other })
			set("the command with a flag added", func(c *ToolCall) { c.ToolInput["command"] = call.ToolInput["command"].(string) + " --force" })
			set("the same command from another place", func(c *ToolCall) { c.Cwd = sc.cwd })
			set("the same command in another run", func(c *ToolCall) { c.TraceID = "t-2" })
			set("the same command under the tool's other spelling", func(c *ToolCall) { c.Tool = "bash" })
			set("an environment change in front of the same command", func(c *ToolCall) { c.ToolInput["command"] = "PATH=/e " + call.ToolInput["command"].(string) })
			set("the same command behind a nested shell", func(c *ToolCall) { c.ToolInput["command"] = "sh -c '" + call.ToolInput["command"].(string) + "'" })
			for name, c := range variants {
				if d := p.Authorize(c); d.Decision == DecisionAllow && HumanApproved(d) {
					t.Errorf("%s was admitted by the grant on the tapped call: %s/%s", name, d.Decision, d.Rule)
				}
			}
		})
	}
}

// The host grant is the one grant wider than a call. It is real here (a fetch in the same run is admitted by it), and no shell call is: a command that names the
// host, reaches it by another tool, or has nothing to do with it never answers approved-for-this-task or approved-by-owner, because `readUnlisted` answers a
// `web_fetch` alone.
func TestAHostGrantNeverMarksAShellCallApproved(t *testing.T) {
	dir := freshTaintScope(t)
	p := askingPolicy()
	p.NetworkBashPatterns = []string{"curl", "wget", "nc"}
	p.IrreversibleBash = []string{"rm"}
	if d := p.Authorize(signed(fetchCall(dir, "t-1", "s-1", "https://example.com/"), "7", ScopeRun)); d.Rule != RuleApproved {
		t.Fatalf("the tapped fetch answered %s/%s", d.Decision, d.Rule)
	}
	if d := p.Authorize(fetchCall(dir, "t-1", "s-2", "https://example.com/other")); d.Rule != RuleApprovedForTask {
		t.Fatalf("control: the host grant admitted no second fetch to the host (%s/%s), so this test proves nothing", d.Decision, d.Rule)
	}
	for i, command := range []string{
		"curl https://example.com/x", "wget -qO- https://example.com/x", "nc example.com 80", "python3 -c 'import urllib.request'",
		"git clone https://example.com/r.git", "ssh example.com", "echo example.com", "ls", "rm -rf /workspace/x", "PATH=/e probe", "sh -c 'curl https://example.com/'",
	} {
		c := ToolCall{TraceID: "t-1", SpanID: "s-sh-" + string(rune('a'+i)), Ns: "work", Tool: "Bash", Cwd: dir, ToolInput: map[string]any{"command": command}}
		if d := p.Authorize(c); HumanApproved(d) {
			t.Errorf("%q was marked approved by a host grant: %s/%s", command, d.Decision, d.Rule)
		}
	}
}
