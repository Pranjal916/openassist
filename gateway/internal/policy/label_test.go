package policy

import (
	"os"
	"path/filepath"
	"reflect"
	"sort"
	"strconv"
	"testing"

	"openassist/gateway/internal/labels"
)

func domainsOf(l labels.Label) []string {
	out := []string{}
	for d := range l.Confidentiality {
		out = append(out, d)
	}
	sort.Strings(out)
	return out
}

// readAs records the read c's tool made, as an allowed call would, and returns its label.
func readAs(t *testing.T, p *Policy, c ToolCall) labels.Label {
	t.Helper()
	if !p.RecordRead(c, Decision{Decision: DecisionAllow}) {
		t.Fatalf("%s: its taint row was not written", c.Tool)
	}
	return LabelOf(c.TraceID)
}

func TestAReadNamesItsDomain(t *testing.T) {
	freshTaintScope(t)
	p := taintPolicy()
	cases := []struct {
		name  string
		tool  string
		input map[string]any
		want  []string
	}{
		{"a synced source note", "memory_read", map[string]any{"path": "sources/calendar/1.md"}, []string{"calendar"}},
		{"a dot-segment detour into sources", "memory_read", map[string]any{"path": "notes/../sources/Mail/1.md"}, []string{"Mail"}},
		{"an own note", "memory_read", map[string]any{"path": "notes/x.md"}, []string{"work"}},
		{"a search over the notes", "memory_search", map[string]any{"query": "x"}, []string{"work"}},
		{"a web fetch", "web_fetch", map[string]any{"url": "https://pypi.org/simple/"}, []string{}},
		{"a web search", SearchToolName, map[string]any{"query": "x"}, []string{}},
		{"a shell", "bash", map[string]any{"command": "ls"}, []string{}},
	}
	for i, tc := range cases {
		trace := "t-domain-" + string(rune('a'+i))
		got := readAs(t, p, ToolCall{TraceID: trace, Ns: "work", Tool: tc.tool, ToolInput: tc.input})
		if got.Integrity != labels.Untrusted {
			t.Errorf("%s: integrity %v, want Untrusted", tc.name, got.Integrity)
		}
		if d := domainsOf(got); !reflect.DeepEqual(d, tc.want) {
			t.Errorf("%s: domains %v, want %v", tc.name, d, tc.want)
		}
	}
}

func TestACrossedBrainReadNamesThatBrain(t *testing.T) {
	freshTaintScope(t)
	root := t.TempDir()
	p := taintPolicy()
	p.Namespaces = map[string]NamespacePolicy{
		"work":     {BrainRoot: filepath.Join(root, "work")},
		"personal": {BrainRoot: filepath.Join(root, "personal")},
		"health":   {BrainRoot: filepath.Join(root, "health")},
	}
	read := func(trace, path string) labels.Label {
		return readAs(t, p, ToolCall{TraceID: trace, Ns: "work", Brains: []string{"personal", "health"},
			Tool: "memory_read", ToolInput: map[string]any{"path": path}})
	}
	if got := domainsOf(read("t-x1", filepath.Join(root, "personal", "notes", "a.md"))); !reflect.DeepEqual(got, []string{"personal"}) {
		t.Errorf("a note in a crossed brain named %v, want [personal]", got)
	}
	if got := domainsOf(read("t-x2", filepath.Join(root, "work", "notes", "a.md"))); !reflect.DeepEqual(got, []string{"work"}) {
		t.Errorf("a note in the run's own brain named %v, want [work]", got)
	}
	if got := domainsOf(read("t-x3", filepath.Join(root, "health", "sources", "fitband", "a.md"))); !reflect.DeepEqual(got, []string{"fitband"}) {
		t.Errorf("a synced source in a crossed brain named %v, want [fitband]", got)
	}
	// A path no granted brain holds falls back to the call's namespace, never to nothing.
	if got := domainsOf(read("t-x4", filepath.Join(root, "elsewhere", "a.md"))); !reflect.DeepEqual(got, []string{"work"}) {
		t.Errorf("a path outside every granted brain named %v, want [work]", got)
	}
}

func TestALabelSurvivesTwoRestartsWithItsDomains(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	p := taintPolicy()
	readAs(t, p, ToolCall{TraceID: "t-r", Ns: "work", Tool: "memory_read", ToolInput: map[string]any{"path": "sources/gmail/1.md"}})
	readAs(t, p, ToolCall{TraceID: "t-r", Ns: "work", Tool: "memory_search", ToolInput: map[string]any{"query": "x"}})

	want := []string{"gmail", "work"}
	for restart := 1; restart <= 2; restart++ { // the first load compacts; the second reads what it wrote
		restartTaint(t)
		got := LabelOf("t-r")
		if got.Integrity != labels.Untrusted || !reflect.DeepEqual(domainsOf(got), want) {
			t.Fatalf("after restart %d: %v %v, want Untrusted %v", restart, got.Integrity, domainsOf(got), want)
		}
	}
}

func TestAChildCarriesItsParentsDomainsAtBothSpawnSites(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	p := taintPolicy()
	readAs(t, p, ToolCall{TraceID: "t-parent", Ns: "work", Tool: "memory_read", ToolInput: map[string]any{"path": "sources/gmail/1.md"}})

	// /turns/begin (turns.go:74) and /turns/child (turns.go:262) both call InheritTaint.
	for _, child := range []string{"t-begin-child", "t-child"} {
		if !InheritTaint("t-parent", child) {
			t.Fatalf("%s: the copy did not reach disk", child)
		}
		if got := domainsOf(LabelOf(child)); !reflect.DeepEqual(got, []string{"gmail"}) {
			t.Errorf("%s: domains %v, want [gmail]", child, got)
		}
	}
	restartTaint(t)
	if got := domainsOf(LabelOf("t-child")); !reflect.DeepEqual(got, []string{"gmail"}) {
		t.Errorf("after a restart the child's domains are %v, want [gmail]", got)
	}
}

func TestLabelOfIntegrityIsExactlyTraceTainted(t *testing.T) {
	dir := freshTaintScope(t)
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	p := taintPolicy()

	// A row written before this change has no domain and must still taint.
	old := `{"op":"taint","trace":"t-old","tool":"web_fetch","what":"pypi.org","at":` +
		strconv.FormatInt(runGrantClock().UnixMilli(), 10) + "}\n"
	if err := os.WriteFile(filepath.Join(dir, "taint-ledger"), []byte(old), 0o640); err != nil {
		t.Fatal(err)
	}
	restartTaint(t)
	readAs(t, p, ToolCall{TraceID: "t-search", Ns: "", Tool: "memory_search", ToolInput: map[string]any{"query": "x"}})

	check := func(when string) {
		t.Helper()
		for _, trace := range []string{"", "t-clean", "t-old", "t-search"} {
			got := LabelOf(trace)
			if want := TraceTainted(trace); (got.Integrity == labels.Untrusted) != want {
				t.Errorf("%s: LabelOf(%q) integrity %v, TraceTainted %v", when, trace, got.Integrity, want)
			}
		}
	}
	check("old rows")
	if LabelOf("t-clean").Integrity != labels.Trusted {
		t.Error("a clean trace is not Trusted")
	}
	if got := LabelOf("t-old"); got.Integrity != labels.Untrusted || len(got.Confidentiality) != 0 {
		t.Errorf("an old row read as %v %v, want Untrusted with no domains", got.Integrity, domainsOf(got))
	}
	if LabelOf("t-search").Integrity != labels.Untrusted {
		t.Error("a path-less read with no namespace read as Trusted")
	}
	if LabelOf("").Integrity != labels.Untrusted {
		t.Error("an unnamed trace read as Trusted")
	}

	restore := BreakTaintLedgerForTest()
	defer restore()
	recordTaint("t-broke", "bash", "", "")
	check("broken ledger")
	if LabelOf("t-clean").Integrity != labels.Untrusted {
		t.Error("a clean trace read as Trusted while the ledger is broken")
	}
}
