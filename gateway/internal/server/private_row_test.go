package server

import (
	"encoding/json"
	"net/http"
	"path/filepath"
	"strings"
	"testing"

	"openassist/gateway/internal/policy"
)

// THE OBSERVATION IS ON THE AUDIT ROW AS CLASS, SOURCE AND WHAT A DECIDING CHECK WOULD DO, NEVER THE VALUE: a call
// the check marks answers as it always did, and its row says `private_match`; a call it does not mark has none.
func TestAPrivateMatchIsOnTheAuditRowAsClassAndSourceNeverTheValue(t *testing.T) {
	policy.ForgetTaint()
	t.Cleanup(policy.ForgetTaint)
	data, scratch := runScratch(t)
	pol := policyWithSources(t)
	pol.Allow = append(pol.Allow, "web_fetch")
	pol.Namespaces = map[string]policy.NamespacePolicy{"work": {ExtraRoots: []string{scratch}}}
	pol.EgressAllowlist, pol.MaxSubagentDepth = []string{"pypi.org"}, 1
	pol.PrivateCheck = &policy.PrivateCheck{Path: filepath.Join(data, "private-marks.bin"), Mode: policy.PrivateObserve}
	pol.PrivateArguments = map[string]map[string]string{"web_fetch": {"url": policy.OutboundURL}}
	srv, _ := executeServer(t, data, pol, false)

	const ssn, key = "123-45-6789", "sk_live_4eC39HqLyjWDarjtT1zdp7dc"
	urls := map[string]string{
		"s-ssn": "https://pypi.org/simple/?token=" + ssn, "s-key": "https://pypi.org/simple/?k=" + key,
		"s-none": "https://pypi.org/simple/?pageToken=41111111111111112345",
	}
	answers := map[string]string{}
	for span, url := range urls {
		call := policy.ToolCall{TraceID: "p-trace", SpanID: span, Ns: "work", Tool: "web_fetch",
			ToolInput: map[string]any{"url": url}}
		code, got := doJSON(t, srv, http.MethodPost, "/authorize", "the-bearer", call)
		if code != http.StatusOK {
			t.Fatalf("%s answered %d %v", span, code, got)
		}
		answers[span], _ = got["rule"].(string)
	}
	if answers["s-ssn"] != answers["s-key"] || answers["s-ssn"] != answers["s-none"] {
		t.Errorf("the check changed an answer: %v", answers)
	}

	want := map[string]string{"s-ssn": `{"class":"ssn","source":"shape","would":"need_approval"}`,
		"s-key": `{"class":"credential","source":"shape","would":"deny"}`, "s-none": ""}
	seen := 0
	for _, row := range auditRows(t, data) {
		span, _ := row["span_id"].(string)
		w, ok := want[span]
		if !ok {
			continue
		}
		seen++
		got := ""
		if m, ok := row["private_match"]; ok {
			raw, _ := json.Marshal(m)
			got = string(raw)
		}
		if got != w {
			t.Errorf("span %s: private_match %s, want %s", span, got, w)
		}
		if strings.Contains(got, ssn) || strings.Contains(got, key) {
			t.Errorf("span %s: the match holds the value: %s", span, got)
		}
	}
	if seen != len(want) {
		t.Fatalf("%d rows found, want %d", seen, len(want))
	}
}

// A DECIDING CHECK ANSWERS ON THE WIRE AND THE ROW HOLDS THE MASK, NEVER THE VALUE: an ID is a card whose reason says its class
// and last digits, a key is a refusal that says neither, and the row carries the match with `masked` for the ID and none for the key.
func TestADecidingCheckAnswersOnTheWireAndTheRowHoldsTheMaskNotTheValue(t *testing.T) {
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

	const ssn, key = "123-45-6789", "sk_live_4eC39HqLyjWDarjtT1zdp7dc"
	want := map[string]struct{ decision, match string }{
		"d-ssn":  {"need_approval", `{"class":"ssn","masked":"•••-••-6789","source":"shape","would":"need_approval"}`},
		"d-key":  {"deny", `{"class":"credential","source":"shape","would":"deny"}`},
		"d-none": {"", ""},
	}
	urls := map[string]string{"d-ssn": "https://pypi.org/simple/?q=" + ssn, "d-key": "https://pypi.org/simple/?k=" + key,
		"d-none": "https://pypi.org/simple/?pageToken=41111111111111112345"}
	for span, url := range urls {
		call := policy.ToolCall{TraceID: "d-trace", SpanID: span, Ns: "work", Tool: "web_fetch", ToolInput: map[string]any{"url": url}}
		code, got := doJSON(t, srv, http.MethodPost, "/authorize", "the-bearer", call)
		if code != http.StatusOK {
			t.Fatalf("%s answered %d %v", span, code, got)
		}
		if got["rule"] == "private-data" != (want[span].decision != "") || want[span].decision != "" && got["decision"] != want[span].decision {
			t.Errorf("%s answered %v/%v, want %q from private-data", span, got["decision"], got["rule"], want[span].decision)
		}
		if reason, _ := got["reason"].(string); strings.Contains(reason, ssn) || strings.Contains(reason, key) {
			t.Errorf("%s: the reason holds the value: %s", span, reason)
		}
	}
	seen := 0
	for _, row := range auditRows(t, data) {
		span, _ := row["span_id"].(string)
		w, ok := want[span]
		if !ok {
			continue
		}
		seen++
		got := ""
		if m, ok := row["private_match"]; ok {
			raw, _ := json.Marshal(m)
			got = string(raw)
		}
		if got != w.match {
			t.Errorf("span %s: private_match %s, want %s", span, got, w.match)
		}
		if reason, _ := row["reason"].(string); strings.Contains(reason, ssn) || strings.Contains(reason, key) || strings.Contains(got, ssn) || strings.Contains(got, key) {
			t.Errorf("span %s: the row holds the value: %v", span, row)
		}
		// THE LEDGER KEEPS THE KIND AND THE LAST DIGITS, NEVER THE NUMBER: the digest of a held call is the permanent record
		// of it, and the card, which shows the exact action, is drawn from the spool and not from here.
		if digestText, _ := row["input_digest"].(string); strings.Contains(digestText, ssn) || strings.Contains(digestText, "123-45") ||
			span == "d-ssn" && !strings.Contains(digestText, "•••-••-6789") {
			t.Errorf("span %s: the row's digest is %q, want the SSN as •••-••-6789 and never whole", span, digestText)
		}
	}
	if seen != len(want) {
		t.Fatalf("%d rows found, want %d", seen, len(want))
	}
}
