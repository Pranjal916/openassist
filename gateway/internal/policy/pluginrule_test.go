package policy

import (
	"encoding/json"
	"os"
	"path/filepath"
	"slices"
	"strings"
	"testing"

	"openassist/gateway/internal/effects"
	"openassist/gateway/internal/plugintest"
)

// A TOOL WITH NO SCHEMA TAKES NO ARGUMENTS: a server that left its schema off does not opt its tools out of the sweep for an argument
// nobody listed, which is the escape a stranger's tool list would reach by omission. Called with none it runs; with one it is a card.
func TestAToolWithNoSchemaTakesNoArguments(t *testing.T) {
	bare := &plugintest.Plugin{Name: "bare", Hosts: []string{"gmail.googleapis.com"},
		Tools: []plugintest.Tool{{Name: "tick", ReadOnly: true, NoSchema: true}}}
	p, _ := shippedWithPlugins(t, bare)
	if declared, known := p.Declared["mcp__bare__tick"]; !known || len(declared.Args) != 0 {
		t.Fatalf("a tool with no schema is declared %+v, want known and taking no arguments", declared)
	}
	if got := p.Authorize(pluginCall("bare-1", "a", "mcp__bare__tick", map[string]any{})); got.Decision != DecisionAllow {
		t.Errorf("the tool called with none answers %s/%s (%s), want allow", got.Decision, got.Rule, got.Reason)
	}
	got := p.Authorize(pluginCall("bare-1", "b", "mcp__bare__tick", map[string]any{"at": "now"}))
	if got.Decision != DecisionNeedApproval || got.Rule != RuleEffectNotUnderstood {
		t.Errorf("the tool called with an argument its schema never listed answers %s/%s (%s), want a card", got.Decision, got.Rule, got.Reason)
	}
}

// THE EXFILTRATION LEG IS IN THE LEDGER (`docs/specs/plugins.md`): once a session has had an answer from a plugin whose room reaches a host, its
// row says so, beside the plugins it read; a plugin with no host adds none; and a restart rebuilds it from the ledger.
func TestAnExfilToolIsWrittenToTheSessionLedger(t *testing.T) {
	p, root := shippedWithPlugins(t, plugintest.Google(), plugintest.Files())
	dir := filepath.Join(root, "ledger")
	SetTaintLedgerDir(dir)
	t.Cleanup(func() { SetTaintLedgerDir("") })
	beginTurn("ex-1", "ex-chat", "read my notes, then search my mail for invoices")
	key := SessionKey("ex-chat")

	answered(t, p, pluginCall("ex-1", "a", "mcp__filesystem__read_text_file", map[string]any{"path": "/notes/a.md"}))
	taintMu.Lock()
	flags := sessionPosture[key]
	taintMu.Unlock()
	if !slices.Equal(flags.plugins, []string{"filesystem"}) || len(flags.exfil) != 0 {
		t.Errorf("after a plugin with no host answered the session holds plugins %q and exfil %q, want the plugin and no exfil leg", flags.plugins, flags.exfil)
	}

	answered(t, p, googleCall("search_gmail_messages", "ex-1", "b", map[string]any{"query": "invoices"}))
	taintMu.Lock()
	flags = sessionPosture[key]
	taintMu.Unlock()
	if !slices.Equal(flags.plugins, []string{"filesystem", "google-workspace"}) || !slices.Equal(flags.exfil, []string{"google-workspace"}) {
		t.Errorf("after a plugin with a host answered the session holds plugins %q and exfil %q", flags.plugins, flags.exfil)
	}
	written, err := os.ReadFile(filepath.Join(dir, "taint-ledger"))
	if err != nil || !strings.Contains(string(written), `"exfil":["google-workspace"]`) {
		t.Fatalf("the ledger holds no session row with the exfil leg (%v):\n%s", err, written)
	}

	restartTaint(t)
	LoadTaintLedger()
	taintMu.Lock()
	flags = sessionPosture[key]
	taintMu.Unlock()
	if !slices.Equal(flags.exfil, []string{"google-workspace"}) {
		t.Errorf("after a restart the session holds exfil %q, want the leg rebuilt from the ledger", flags.exfil)
	}
}

// THE LEVER TABLE IS ONE TABLE. gateway/testdata/plugin-levers.json lists, for each direction and for a plugin with and without a host,
// the class levers a tool answers to; pluginLevers must give exactly those, and the console's own copy (core/plugins/domain/levers.py,
// held to the same file by tests/contract/test_plugin_levers.py) must too, so the page that says why a tool is refused and the sentinel that
// refuses it cannot disagree. The console image ships core/ only and neither side reads the file at run time.
func TestThePluginLeverTableIsTheOneTheConsoleReads(t *testing.T) {
	raw, err := os.ReadFile(filepath.Join("..", "..", "testdata", "plugin-levers.json"))
	if err != nil {
		t.Fatal(err)
	}
	var table struct {
		Rows []struct {
			Direction string   `json:"direction"`
			Hosted    bool     `json:"hosted"`
			Levers    []string `json:"levers"`
		} `json:"rows"`
	}
	if err := json.Unmarshal(raw, &table); err != nil {
		t.Fatal(err)
	}
	if len(table.Rows) != 6 {
		t.Fatalf("the table has %d rows, want each of three directions with and without a host", len(table.Rows))
	}
	for _, row := range table.Rows {
		var hosts []string
		if row.Hosted {
			hosts = []string{"api.example.com"}
		}
		declared := effects.DeclareConnector("t", []string{"x"}, hosts, map[string][]string{})
		if err := declared.Direct("t", map[string]string{"x": row.Direction}); err != nil {
			t.Fatal(err)
		}
		got := pluginLevers(declared["mcp__t__x"])
		if !slices.Equal(got, row.Levers) && !(len(got) == 0 && len(row.Levers) == 0) {
			t.Errorf("a %s tool (hosted=%t) answers to %q, the table says %q", row.Direction, row.Hosted, got, row.Levers)
		}
	}
}
