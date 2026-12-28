package server

import (
	"encoding/json"
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"testing"

	"openassist/gateway/internal/policy"
)

// A PRIVATE-DATA CARD CARRIES ITS FROM, TO AND WHAT-LEAVES UNDER THE TAG (docs/specs/park-resume.md, "The private-data card"): the held spool holds the structured match,
// the lines that say what leaves, the labels of what the session read and the host, and the preview tag the guard mints is the one over exactly those.

const (
	cardSSN = "123-45-6789"
	cardKey = "sk_live_4eC39HqLyjWDarjtT1zdp7dc"
)

// privateCardServer is a deciding private-data check over a web fetch, with the key the tag is minted under.
func privateCardServer(t *testing.T) (*gatewayServer, string) {
	t.Helper()
	t.Setenv("OPENASSIST_APPROVAL_KEY", spendKey)
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	data, scratch := runScratch(t)
	pol := policyWithSources(t)
	pol.Allow = append(pol.Allow, "web_fetch")
	pol.Namespaces = map[string]policy.NamespacePolicy{"work": {ExtraRoots: []string{scratch}}}
	pol.EgressAllowlist, pol.MaxSubagentDepth = []string{"pypi.org"}, 1
	pol.PrivateCheck = &policy.PrivateCheck{Path: filepath.Join(data, "private-marks.bin"), Mode: policy.PrivateDecide}
	pol.PrivateArguments = map[string]map[string]string{"web_fetch": {"url": policy.OutboundURL}}
	srv, _ := executeServer(t, data, pol, false)
	return srv, data
}

func heldSpool(t *testing.T, data, span string) map[string]any {
	t.Helper()
	raw, err := os.ReadFile(filepath.Join(data, "audit", "held", span+".json"))
	if err != nil {
		t.Fatalf("the held spool for %s: %v", span, err)
	}
	var held map[string]any
	if err := json.Unmarshal(raw, &held); err != nil {
		t.Fatal(err)
	}
	return held
}

func strs(v any) []string {
	var out []string
	for _, x := range v.([]any) {
		out = append(out, x.(string))
	}
	return out
}

func TestAPrivateCardCarriesItsFromToAndWhatLeavesUnderTheTag(t *testing.T) {
	srv, data := privateCardServer(t)
	policy.RecordTaintForTest("c-trace", "mcp__grafana__query", "")
	policy.RecordTaintForTest("c-trace", "memory_read", "notes/people/sam-lee.md")
	call := policy.ToolCall{TraceID: "c-trace", SpanID: "c-ssn", Ns: "work", Tool: "web_fetch",
		ToolInput: map[string]any{"url": "https://pypi.org/simple/?q=" + cardSSN}}
	code, got := doJSON(t, srv, http.MethodPost, "/authorize", "the-bearer", call)
	if code != http.StatusOK || got["rule"] != "private-data" || got["decision"] != "need_approval" {
		t.Fatalf("the SSN fetch answered %d %v/%v, want a private-data pause", code, got["decision"], got["rule"])
	}
	held := heldSpool(t, data, "c-ssn")
	match, _ := held["private_match"].(map[string]any)
	if match["class"] != "ssn" || match["source"] != "shape" || match["masked"] != "•••-••-6789" || match["would"] != "need_approval" {
		t.Errorf("the spool's match is %v", match)
	}
	leaves, sources := strs(held["leaves"]), strs(held["sources"])
	if len(leaves) != 1 || leaves[0] != "A social security number (•••-••-6789)" {
		t.Errorf("what leaves reads %q", leaves)
	}
	if strings.Join(sources, "|") != "mcp__grafana__query|memory_read notes/people/sam-lee.md" || held["host"] != "pypi.org" {
		t.Errorf("From reads %q and To reads %v", sources, held["host"])
	}
	extra := policy.PreviewExtra{Match: &policy.PrivateMatch{Class: "ssn", Source: "shape", Would: "need_approval", Masked: "•••-••-6789"},
		Leaves: leaves, Sources: sources, Host: "pypi.org"}
	if want := policy.PreviewMAC("c-trace", "c-ssn", "web_fetch", held["action"].(string), held["input_sha256"].(string), extra); want == "" || held["preview_mac"] != want {
		t.Errorf("the spool's tag is %v, want the guard's tag over the action and the block (%s)", held["preview_mac"], want)
	}
	// Any other held call carries none of it.
	plain := policy.ToolCall{TraceID: "c-trace", SpanID: "c-plain", Ns: "work", Tool: "Bash", Cwd: filepath.Join(data, "scratch", "run-1"),
		ToolInput: map[string]any{"command": "rm -rf ./build"}}
	if _, out := doJSON(t, srv, http.MethodPost, "/authorize", "the-bearer", plain); out["decision"] == "need_approval" {
		other := heldSpool(t, data, "c-plain")
		for _, k := range []string{"private_match", "leaves", "sources", "host"} {
			if _, has := other[k]; has {
				t.Errorf("a card that is not a private-data card carries %s", k)
			}
		}
	}
}

// NO RAW VALUE REACHES THE CARD'S PRIVATE BLOCK, THE ROW OR THE REASON: the SSN is in the call, in a label of an earlier read and in
// nothing else the block holds; a key shape in a label is not kept at all.
func TestNoRawValueInThePrivateBlock(t *testing.T) {
	srv, data := privateCardServer(t)
	policy.RecordTaintForTest("w-trace", "memory_read", "notes/ssn-"+cardSSN+".md")
	policy.RecordTaintForTest("w-trace", "web_fetch", "https://pypi.org/simple/?k="+cardKey)
	call := policy.ToolCall{TraceID: "w-trace", SpanID: "w-ssn", Ns: "work", Tool: "web_fetch",
		ToolInput: map[string]any{"url": "https://pypi.org/simple/?q=" + cardSSN}}
	code, got := doJSON(t, srv, http.MethodPost, "/authorize", "the-bearer", call)
	if code != http.StatusOK || got["rule"] != "private-data" {
		t.Fatalf("the SSN fetch answered %d %v/%v", code, got["decision"], got["rule"])
	}
	held := heldSpool(t, data, "w-ssn")
	block, _ := json.Marshal(map[string]any{"match": held["private_match"], "leaves": held["leaves"], "sources": held["sources"], "host": held["host"]})
	for _, value := range []string{cardSSN, "123456789", cardKey} {
		if strings.Contains(string(block), value) {
			t.Errorf("the private block holds %q: %s", value, block)
		}
	}
	if reason, _ := got["reason"].(string); strings.Contains(reason, cardSSN) {
		t.Errorf("the reason holds the value: %s", reason)
	}
	for _, row := range auditRows(t, data) {
		raw, _ := json.Marshal(row)
		if strings.Contains(string(raw), cardSSN) || strings.Contains(string(raw), cardKey) {
			t.Errorf("an audit row holds the value: %s", raw)
		}
	}
	// The labels are there, masked: the owner is told a read happened, not what it held.
	if sources := strs(held["sources"]); len(sources) != 2 || !strings.Contains(sources[0], "•••-••-6789") || sources[1] != "[a key, not kept]" {
		t.Errorf("From reads %q, want the SSN masked and the key not kept", sources)
	}
}
